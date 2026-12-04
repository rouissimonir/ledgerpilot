"""One line of rationale per finding. Falls back to a template when there is no model or the
model fails, so a scan always produces something a reviewer can read."""

from __future__ import annotations

from typing import Any

from ledgerpilot_agent.model import RationaleModel

MAX_RATIONALE = 2000


def template(finding: dict[str, Any]) -> str:
    codes = ", ".join(finding["accountCodes"])
    return f"{finding['type']} on {codes} for {finding['amountMinor']} {finding['currency']}"


def explain(finding: dict[str, Any], model: RationaleModel | None = None) -> str:
    if model is not None:
        try:
            text = model.rationale(finding).strip()
        except Exception:  # noqa: BLE001 - any model failure falls back to the template
            text = ""
        if text:
            return text[:MAX_RATIONALE]
    return template(finding)
