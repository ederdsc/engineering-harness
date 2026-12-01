"""Preview and apply an explicit project pin change; retain a reversible receipt."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
from dataclasses import replace
from pathlib import Path, PurePosixPath

import yaml
from yaml.nodes import MappingNode, ScalarNode

from .config import CONFIG_NAME, load_yaml, mapping, parse_config
from .files import directory_fd, existing, read_file
from .installation import CONTEXT_DOCS, SKILL_DIRS, resource
from .local_state import DIRECTORY, atomic_write
from .project import HarnessError, common_dir

PIN_FIELD = "harness_version"
CONFIG_PATH = PurePosixPath(CONFIG_NAME)
MAX_CONFIG = 64 * 1024 + 1
PREDECESSORS = {"0.2.0": frozenset({"0.1.0"})}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pin(data: bytes) -> str:
    pin = mapping(load_yaml(data), CONFIG_NAME).get(PIN_FIELD)
    if not isinstance(pin, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", pin):
        raise HarnessError("O pin deve ser uma versão estável explícita.")
    return pin


def _rewrite(data: bytes, old: str, target: str) -> bytes:
    before = parse_config(data, old)
    try:
        source = data.decode("utf-8")
        document = yaml.compose(source, Loader=yaml.SafeLoader)
    except (UnicodeError, ValueError, yaml.YAMLError, RecursionError):
        raise HarnessError("A atualização requer configuração UTF-8 válida.") from None
    if isinstance(document, MappingNode):
        for key, value in document.value:
            if isinstance(key, ScalarNode) and key.value == PIN_FIELD:
                start, end = value.start_mark.index, value.end_mark.index
                scalar = source[start:end]
                if (
                    scalar in {old, f"'{old}'", f'"{old}"'}
                    and start > key.end_mark.index
                ):
                    updated = (
                        source[:start] + scalar.replace(old, target) + source[end:]
                    ).encode()
                    if parse_config(updated, target) == replace(
                        before, harness_version=target
                    ):
                        return updated
                break
    raise HarnessError("Use um escalar simples de versão no campo harness_version.")


def _document_preview(project: Path) -> dict[str, str]:
    templates = {
        path: resource("templates", PurePosixPath(path).name).read_bytes()
        for path in ("CLAUDE.md", *(path for path, _ in CONTEXT_DOCS))
    }
    skills = [item for item in resource("skills").iterdir() if item.is_dir()]
    for base in SKILL_DIRS.values():
        for item in skills:
            templates[f"{base}/{item.name}/SKILL.md"] = item.joinpath(
                "SKILL.md"
            ).read_bytes()
    result = {}
    for name in sorted({"AGENTS.md", *templates}):
        path = PurePosixPath(name)
        try:
            if not existing(project, path):
                continue
            reference = templates.get(name)
            if reference is None:
                result[name] = "preservado_projeto"
            elif read_file(project, path, len(reference) + 1) == reference:
                result[name] = "preservado_igual_modelo"
            else:
                result[name] = "preservado_divergente"
        except (HarnessError, OSError):
            result[name] = "preservado_nao_inspecionado"
    return result


def _receipt_path(project: Path, after: bytes) -> PurePosixPath:
    checkout = digest(os.fsencode(project))
    return PurePosixPath(DIRECTORY, "versions", checkout, f"{digest(after)}.json")


def _receipt(old: str, target: str, before: bytes, after: bytes) -> dict[str, object]:
    return {
        "schema": 1,
        "previous": old,
        "target": target,
        "previous_sha256": digest(before),
        "target_sha256": digest(after),
    }


def _read_receipt(state: Path, path: PurePosixPath) -> dict[str, object]:
    try:
        raw = read_file(state, path, 4097)
        if len(raw) > 4096:
            raise ValueError
        result = json.loads(raw)
    except FileNotFoundError:
        raise HarnessError(
            "Sem backup para este conteúdo. Verifique alterações locais."
        ) from None
    except (ValueError, RecursionError):
        raise HarnessError("Recibo de rollback inválido.") from None
    if not isinstance(result, dict):
        raise HarnessError("Recibo de rollback inválido.")
    return result


def _plan(
    project: Path, state: Path, installed: str, data: bytes, rollback: bool
) -> tuple[str, bytes, dict[str, object] | None]:
    old = _pin(data)
    supported = PREDECESSORS.get(installed, frozenset())
    if rollback:
        entry = _read_receipt(state, _receipt_path(project, data))
        previous = entry.get("previous")
        if (
            old != installed
            or not isinstance(previous, str)
            or previous not in supported
        ):
            raise HarnessError(
                "O recibo não corresponde às versões instaladas e suportadas."
            )
        updated = _rewrite(data, old, previous)
        if entry != _receipt(previous, old, updated, data):
            raise HarnessError("O recibo não corresponde aos hashes de rollback.")
        return previous, updated, None
    if old == installed:
        parse_config(data, installed)
        return old, data, None
    if old not in supported:
        raise HarnessError("Não há migração validada entre o pin e a versão instalada.")
    updated = _rewrite(data, old, installed)
    return installed, updated, _receipt(old, installed, data, updated)


def update(
    project: Path, installed: str, args: argparse.Namespace
) -> dict[str, object]:
    if args.apply != (args.expect_sha256 is not None):
        raise HarnessError("--apply exige --expect-sha256 do preview.")
    before = read_file(project, CONFIG_PATH, MAX_CONFIG)
    before_hash = digest(before)
    state = common_dir(project)
    target, after, receipt = _plan(project, state, installed, before, args.rollback)
    result: dict[str, object] = {
        "operation": "rollback" if args.rollback else "update",
        "status": "unchanged" if before == after else "preview",
        "path": CONFIG_NAME,
        "previous": _pin(before),
        "target": target,
        "expected_sha256": before_hash,
        "result_sha256": digest(after),
        "documents": _document_preview(project),
    }
    if not args.apply:
        return result
    with directory_fd(project, ()) as root:
        fcntl.flock(root, fcntl.LOCK_EX)
        if (
            args.expect_sha256 != before_hash
            or read_file(project, CONFIG_PATH, MAX_CONFIG) != before
        ):
            raise HarnessError(
                "A configuração mudou desde o preview. Gere um novo plano."
            )
        if before == after:
            return result
        config = os.stat(CONFIG_NAME, dir_fd=root, follow_symlinks=False)
        if not stat.S_ISREG(config.st_mode):
            raise HarnessError("A configuração deve continuar sendo um arquivo comum.")
        if receipt is not None:
            path = _receipt_path(project, after)
            with directory_fd(state, path.parts[:-1], create=True) as parent:
                if existing(state, path):
                    if _read_receipt(state, path) != receipt:
                        raise HarnessError(
                            "Existe um backup conflitante. Atualização cancelada."
                        )
                else:
                    payload = (json.dumps(receipt, sort_keys=True) + "\n").encode()
                    atomic_write(parent, path.name, payload)
        if read_file(project, CONFIG_PATH, MAX_CONFIG) != before:
            raise HarnessError(
                "A configuração mudou antes da gravação. Gere um novo plano."
            )
        atomic_write(root, CONFIG_NAME, after, mode=config.st_mode & 0o777)
    result["status"] = "applied"
    return result


def add_update_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser("update", help="planeja ou aplica mudança de pin")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--expect-sha256")
    parser.add_argument("--rollback", action="store_true")
