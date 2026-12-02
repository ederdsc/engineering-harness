"""Normalized audit events for the commands that own the underlying actions."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from .events import emit_event
from .project import HarnessError


def record_event(project: Path, kind: str, *, source: str, **fields: object) -> None:
    model = fields.get("model")
    if isinstance(model, str) and not re.fullmatch(
        r"[A-Za-z0-9_.:-]+(?:/[A-Za-z0-9_.:-]+)?", model
    ):
        fields.pop("model")
    try:
        emit_event(project, kind, source=source, **fields)
    except (HarnessError, OSError):
        # The action's committed receipt remains authoritative if its audit write fails.
        print(
            f"harness: evento {kind} não registrado. Verifique o log local.",
            file=sys.stderr,
        )
