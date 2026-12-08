"""Faithfulness of one rationale to its finding. Standard library only; no model is used as a judge.

A rationale is faithful when it names the finding type, every account code, and the repair amount,
and cites no other number of three or more digits. Numbers are matched as whole digit runs, so
``500`` does not match inside ``5000`` and ``1000`` does not match inside ``10000``.
"""

from __future__ import annotations

import re
from typing import Any

_NUMBER = re.compile(r"(?<!\d)\d{3,}(?!\d)")


def _has_number(text: str, number: str) -> bool:
    return re.search(rf"(?<!\d){re.escape(number)}(?!\d)", text) is not None


def other_amounts(text: str, finding: dict[str, Any]) -> list[str]:
    """Every whole number of 3+ digits in ``text`` that is neither the amount nor an account code."""
    allowed = {str(finding["amountMinor"]), *(str(code) for code in finding["accountCodes"])}
    return [number for number in _NUMBER.findall(text) if number not in allowed]


def faithful(text: str, finding: dict[str, Any]) -> bool:
    if re.search(rf"\b{re.escape(str(finding['type']))}\b", text) is None:
        return False
    if not all(_has_number(text, str(code)) for code in finding["accountCodes"]):
        return False
    if not _has_number(text, str(finding["amountMinor"])):
        return False
    return not other_amounts(text, finding)
