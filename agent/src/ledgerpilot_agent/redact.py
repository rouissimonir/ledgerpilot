"""Drop free-text fields before anything is logged, traced, or stored outside the ledger."""

from __future__ import annotations

from typing import Any

REDACTED_KEYS = frozenset({"description", "memo", "rationale", "prompt"})


def redact(value: Any) -> Any:
    """A copy of ``value`` without the free-text keys, at every level of nested dicts and lists."""
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items() if key not in REDACTED_KEYS}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value
