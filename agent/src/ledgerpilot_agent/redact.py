"""Drop free-text fields before anything is logged, traced, or stored outside the ledger."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any

REDACTED_KEYS = frozenset({"description", "memo", "rationale", "prompt"})

# The only keys a cloud log line may carry: ids, account codes, minor units, and outcomes.
LOG_ALLOWLIST = (
    "runId",
    "findingId",
    "findingType",
    "accountCodes",
    "amountMinor",
    "currency",
    "decision",
    "modelId",
    "guardrailAction",
)

LOGGER = logging.getLogger("ledgerpilot.cloud")
LOGGER.setLevel(logging.INFO)


def redact(value: Any) -> Any:
    """A copy of ``value`` without the free-text keys, at every level of nested dicts and lists."""
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items() if key not in REDACTED_KEYS}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def allow(record: Mapping[str, Any]) -> dict[str, Any]:
    """Allowlisted keys only, after redact. Keys the record does not carry are not added."""
    clean = redact(dict(record))
    return {key: clean[key] for key in LOG_ALLOWLIST if key in clean and clean[key] is not None}


def log_event(record: Mapping[str, Any], logger: logging.Logger | None = None) -> dict[str, Any]:
    """Log ``json.dumps(allow(record), sort_keys=True)`` and return that dict."""
    line = allow(record)
    (logger or LOGGER).info(json.dumps(line, sort_keys=True))
    return line
