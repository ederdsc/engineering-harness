"""Small validation helpers for user-supplied checkpoint references and labels."""

import re

from .project import HarnessError

SENSITIVE_TEXT = re.compile(
    r"(?i)(?:-----BEGIN [A-Z ]*PRIVATE KEY-----|\bbearer\s+\S+|"
    r"\b(?:api[_-]?key|password|passwd|access[_-]?token|refresh[_-]?token|token|secret)\s*[:=]\s*\S+|"
    r"\b(?:sk-(?:ant-|proj-)?|gh[pousr]_|github_pat_)[A-Za-z0-9_-]{12,}|"
    r"\b[A-Z][A-Z0-9+.-]*://[^/\s:@]+:[^/\s@]+@)"
)


def label(value: object, field: str, *, limit: int = 2048) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or any(ord(c) < 32 for c in value)
    ):
        raise HarnessError(f"{field} deve ser texto curto sem caracteres de controle.")
    if SENSITIVE_TEXT.search(value):
        raise HarnessError(
            f"{field} parece conter credenciais. Registre somente referências."
        )
    return value


def string_field(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
