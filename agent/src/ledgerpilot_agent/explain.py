"""One line of rationale per finding. Falls back to a template when there is no model or the
model fails, so a scan always produces something a reviewer can read."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from ledgerpilot_agent.model import RationaleModel

MAX_RATIONALE = 2000


@dataclass(frozen=True)
class Explanation:
    text: str
    source: Literal["model", "template"]
    error: str | None = None


def template(finding: dict[str, Any]) -> str:
    codes = ", ".join(finding["accountCodes"])
    return f"{finding['type']} on {codes} for {finding['amountMinor']} {finding['currency']}"


def explain_finding(finding: dict[str, Any], model: RationaleModel | None = None) -> Explanation:
    """The model's sentence when it returns one, otherwise the template. ``source`` says which."""
    if model is not None:
        try:
            text = model.rationale(finding).strip()
        except Exception as error:  # noqa: BLE001 - any model failure falls back to the template
            return Explanation(template(finding), "template", type(error).__name__)
        if text:
            return Explanation(text[:MAX_RATIONALE], "model")
    return Explanation(template(finding), "template")


def explain(finding: dict[str, Any], model: RationaleModel | None = None) -> str:
    return explain_finding(finding, model).text
