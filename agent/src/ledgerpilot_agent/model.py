"""The model seam. The graph only asks a model for a sentence of rationale; it never asks one
for an amount, an account, or a decision."""

from __future__ import annotations

from typing import Any, Protocol


class RationaleModel(Protocol):
    def rationale(self, finding: dict[str, Any]) -> str: ...


class StubModel:
    """Deterministic stand-in used by tests and by default. Returns a fixed sentence per type."""

    def __init__(self, text: str | None = None) -> None:
        self.text = text
        self.calls: list[dict[str, Any]] = []

    def rationale(self, finding: dict[str, Any]) -> str:
        self.calls.append(finding)
        return self.text if self.text is not None else f"{finding['type']} flagged by the scanner rule."
