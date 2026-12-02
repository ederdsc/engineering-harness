"""Freeze and compare operator-recorded pairs without starting agent sessions."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, BinaryIO

from .compare import VARIANTS, ExecutionError, InputError, publish, unique_object

METHOD = "paired-real-agent-recording"
MAX_JSON_BYTES = 1024 * 1024
MAX_PAIRS = 32
CONTEXT = {"provider", "model", "effort", "runtime", "environment"}
BUDGET_METRICS = ("wall_ms", "tokens_total", "cost_microusd")
METRICS = (
    "acceptance_passed",
    "tests_passed",
    "tests_total",
    "regressions",
    "rework_cycles",
    "human_interventions",
    "wall_ms",
    "cpu_ms",
    "peak_rss_bytes",
    "tokens_total",
    "cost_microusd",
)
SOURCES = {"clock", "provider", "reviewer", "runner", "test_report", "manual"}
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:@+\-]{0,127}")
COMMIT = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
DIGEST = re.compile(r"[a-f0-9]{64}")


def object_fields(value: object, keys: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or value.keys() != keys:
        raise InputError(f"campos inválidos em {label}")
    return value


def identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise InputError(f"{label} exige um identificador curto")
    return value


def integer(value: object, label: str, lower: int = 0) -> int:
    if type(value) is not int or not lower <= value <= 10**18:
        raise InputError(f"{label} exige um inteiro entre {lower} e 10^18")
    return value


def open_regular(path: Path) -> BinaryIO:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    stream = os.fdopen(fd, "rb")
    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
        stream.close()
        raise InputError("a entrada deve ser um arquivo regular")
    return stream


def digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open_regular(path) as stream:
        while chunk := stream.read(64 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path) -> tuple[object, str]:
    with open_regular(path) as stream:
        data = stream.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise InputError("entrada JSON excede 1 MiB")
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, RecursionError) as error:
        raise InputError("JSON inválido") from error
    return value, hashlib.sha256(data).hexdigest()


def existing_commit(project: Path, expected: str) -> str:
    if not COMMIT.fullmatch(expected):
        raise InputError("--commit exige o SHA completo de um commit")
    result = subprocess.run(
        [
            "git",
            "--no-replace-objects",
            "rev-parse",
            "--verify",
            f"{expected}^{{commit}}",
        ],
        cwd=project,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if result.returncode or result.stdout.strip() != expected:
        raise InputError("o commit indicado está indisponível no repositório")
    return expected


def pair_order(pair: int) -> list[str]:
    return list(VARIANTS if pair % 2 else reversed(VARIANTS))


def plan_real(args: argparse.Namespace) -> dict[str, Any]:
    pairs = integer(args.pairs, "pairs", 1)
    if pairs > MAX_PAIRS:
        raise InputError(f"máximo de {MAX_PAIRS} pares por plano")
    try:
        harness_version = version("engineering-harness")
    except PackageNotFoundError as error:
        raise ExecutionError("instale o Harness com uv sync --locked") from error
    return {
        "schema": 1,
        "method": METHOD,
        "harness_version": harness_version,
        "context": {
            **{name: identifier(getattr(args, name), name) for name in sorted(CONTEXT)},
            "revision": existing_commit(args.project, args.commit),
            "task_sha256": digest_file(args.task),
            "acceptance_sha256": digest_file(args.acceptance),
        },
        "criteria_total": integer(args.criteria_total, "criteria_total", 1),
        "budget_per_arm": {
            "wall_ms": integer(args.max_wall_seconds * 1_000, "wall_ms", 1),
            "tokens_total": integer(args.max_tokens, "tokens_total", 1),
            "cost_microusd": integer(args.max_cost_microusd, "cost_microusd"),
        },
        "schedule": [
            {"pair": pair, "order": pair_order(pair)} for pair in range(1, pairs + 1)
        ],
    }


def validate_plan(value: object) -> dict[str, Any]:
    plan = object_fields(
        value,
        {
            "schema",
            "method",
            "harness_version",
            "context",
            "criteria_total",
            "budget_per_arm",
            "schedule",
        },
        "plano",
    )
    if (
        type(plan["schema"]) is not int
        or plan["schema"] != 1
        or plan["method"] != METHOD
    ):
        raise InputError("esquema ou método do plano inválido")
    identifier(plan["harness_version"], "harness_version")
    context = object_fields(
        plan["context"],
        CONTEXT | {"revision", "task_sha256", "acceptance_sha256"},
        "context",
    )
    for name in CONTEXT:
        identifier(context[name], name)
    if not COMMIT.fullmatch(identifier(context["revision"], "revision")):
        raise InputError("revision exige SHA completo")
    for name in ("task_sha256", "acceptance_sha256"):
        if not DIGEST.fullmatch(identifier(context[name], name)):
            raise InputError(f"{name} exige SHA-256")
    integer(plan["criteria_total"], "criteria_total", 1)
    limits = object_fields(plan["budget_per_arm"], set(BUDGET_METRICS), "orçamento")
    for name in BUDGET_METRICS:
        integer(limits[name], name, int(name != "cost_microusd"))
    schedule = plan["schedule"]
    if not isinstance(schedule, list) or not 1 <= len(schedule) <= MAX_PAIRS:
        raise InputError("quantidade inválida de pares")
    for pair, entry in enumerate(schedule, 1):
        row = object_fields(entry, {"pair", "order"}, "agenda")
        if integer(row["pair"], "pair", 1) != pair or row["order"] != pair_order(pair):
            raise InputError("a ordem dos braços deve alternar a cada par")
    return plan


def measure(value: object, name: str) -> dict[str, Any]:
    if isinstance(value, dict) and value.get("value") is None:
        unavailable = object_fields(value, {"value", "source", "reason"}, name)
        if unavailable["source"] != "unavailable":
            raise InputError(f"{name} sem medida deve usar source unavailable")
        identifier(unavailable["reason"], "reason")
        return unavailable
    measured = object_fields(value, {"value", "source", "reference"}, name)
    source = identifier(measured["source"], f"{name}.source")
    if source not in SOURCES:
        raise InputError(f"fonte inválida da medida {name}")
    integer(measured["value"], name)
    identifier(measured["reference"], "reference")
    return measured


def validate_arm(
    entry: object, plan: dict[str, Any], pair: int, position: int, variant: str
) -> dict[str, Any]:
    row = object_fields(
        entry,
        {
            "pair",
            "position",
            "variant",
            "context",
            "harness_version",
            "execution_ref",
            "budget_control_ref",
            "measurements",
        },
        "braço",
    )
    if (
        integer(row["pair"], "pair", 1) != pair
        or integer(row["position"], "position", 1) != position
        or row["variant"] != variant
    ):
        raise InputError("a ordem observada diverge do plano pareado")
    if row["context"] != plan["context"]:
        raise InputError("o contexto observado diverge do plano pareado")
    expected_version = plan["harness_version"] if variant == "with_harness" else None
    if row["harness_version"] != expected_version:
        raise InputError("a versão do Harness diverge do braço planejado")
    identifier(row["execution_ref"], "execution_ref")
    identifier(row["budget_control_ref"], "budget_control_ref")
    fields = object_fields(row["measurements"], set(METRICS), "medições")
    measurements = {name: measure(fields[name], name) for name in METRICS}
    criteria = measurements["acceptance_passed"]["value"]
    passed = measurements["tests_passed"]["value"]
    total = measurements["tests_total"]["value"]
    if (criteria is not None and criteria > plan["criteria_total"]) or (
        passed is not None and total is not None and passed > total
    ):
        raise InputError("contagem de critérios ou testes inconsistente")
    return {**row, "measurements": measurements}


def budget_status(arm: dict[str, Any], limits: dict[str, int]) -> dict[str, str]:
    outcomes = {}
    for name, maximum in limits.items():
        value = arm["measurements"][name]["value"]
        if value is None:
            outcomes[name] = "unverified"
        elif value > maximum:
            outcomes[name] = "exceeded"
        else:
            outcomes[name] = "within_reported_limit"
    return outcomes


def pair_difference(arms: list[dict[str, Any]], eligible: bool) -> dict[str, Any]:
    by_variant = {arm["variant"]: arm["measurements"] for arm in arms}
    baseline, treatment = (by_variant[variant] for variant in VARIANTS)
    differences = {}
    for name in METRICS:
        before, after = baseline[name], treatment[name]
        if not eligible:
            differences[name] = {"value": None, "reason": "budget_not_verified"}
        elif before["value"] is None or after["value"] is None:
            differences[name] = {"value": None, "reason": "measurement_unavailable"}
        elif before["source"] != after["source"]:
            differences[name] = {"value": None, "reason": "source_mismatch"}
        else:
            differences[name] = {"value": after["value"] - before["value"]}
    return differences


def compare_real(args: argparse.Namespace) -> dict[str, Any]:
    plan_value, plan_digest = read_json(args.plan)
    plan = validate_plan(plan_value)
    authorization = identifier(args.authorization, "authorization")
    observations, observations_digest = read_json(args.observations)
    document = object_fields(
        observations, {"schema", "plan_sha256", "arms"}, "observações"
    )
    if type(document["schema"]) is not int or document["schema"] != 1:
        raise InputError("esquema de observações inválido")
    if document["plan_sha256"] != plan_digest:
        raise InputError("as observações referenciam outro plano")
    rows = document["arms"]
    if not isinstance(rows, list) or len(rows) != 2 * len(plan["schedule"]):
        raise InputError("registre exatamente dois braços para cada par")
    pairs = []
    seen = set()
    for entry in plan["schedule"]:
        pair = entry["pair"]
        arms = []
        for position, variant in enumerate(entry["order"], 1):
            arm = validate_arm(
                rows[(pair - 1) * 2 + position - 1], plan, pair, position, variant
            )
            if arm["execution_ref"] in seen:
                raise InputError("cada braço deve ter um identificador de sessão único")
            seen.add(arm["execution_ref"])
            arm["budget_status"] = budget_status(arm, plan["budget_per_arm"])
            arms.append(arm)
        eligible = all(
            status == "within_reported_limit"
            for arm in arms
            for status in arm["budget_status"].values()
        )
        pairs.append(
            {
                "pair": pair,
                "eligible": eligible,
                "arms": arms,
                "with_minus_without": pair_difference(arms, eligible),
            }
        )
    return {
        "schema": 1,
        "method": METHOD,
        "evidence_origin": "operator_recording",
        "authorization": authorization,
        "plan_sha256": plan_digest,
        "observations_sha256": observations_digest,
        "plan": plan,
        "pairs": pairs,
        "summary": {
            "eligible_pairs": sum(pair["eligible"] for pair in pairs),
            "excluded_pairs": sum(not pair["eligible"] for pair in pairs),
        },
    }


def configure_commands(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    plan = commands.add_parser(
        "plan-real", help="fixa o plano pareado para sessões reais"
    )
    plan.add_argument("--project", type=Path, required=True)
    plan.add_argument("--commit", required=True)
    plan.add_argument("--task", type=Path, required=True)
    plan.add_argument("--acceptance", type=Path, required=True)
    plan.add_argument("--criteria-total", type=int, required=True)
    for name in sorted(CONTEXT):
        plan.add_argument(f"--{name}", required=True)
    plan.add_argument("--pairs", type=int, required=True)
    plan.add_argument("--max-wall-seconds", type=int, required=True)
    plan.add_argument("--max-tokens", type=int, required=True)
    plan.add_argument("--max-cost-microusd", type=int, required=True)
    plan.add_argument("--output", type=Path, required=True)

    compare = commands.add_parser(
        "compare-real", help="registra observações de sessões reais"
    )
    compare.add_argument("--plan", type=Path, required=True)
    compare.add_argument("--observations", type=Path, required=True)
    compare.add_argument("--authorization", required=True)
    compare.add_argument("--output", type=Path, required=True)


def run_real(args: argparse.Namespace) -> int:
    if args.output.exists() or args.output.is_symlink():
        raise InputError("o destino já existe")
    if args.command == "plan-real":
        report = plan_real(args)
        exit_code = 0
    else:
        report = compare_real(args)
        exit_code = int(report["summary"]["excluded_pairs"] > 0)
    publish(args.output, report)
    return exit_code
