"""A report of one live model run over the seeded snapshot.

``live_report`` scans the snapshot, asks the model for one sentence per seeded bug, and scores each
sentence with the faithfulness check and the amount guardrail. The report carries ids, flags, and
counts only. The model's text is never written into it, and an error is recorded as a stop reason or
an exception class name, never as a message.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ledgerpilot_agent.explain import template
from ledgerpilot_agent.handler import model_id_of
from ledgerpilot_agent.model import RationaleModel
from ledgerpilot_agent.scan import Finding, scan
from ledgerpilot_agent.score import faithful, other_amounts

CLEAN_IDS = frozenset({"c01", "c02", "c03"})


def _ids_for_refs(snapshot: Mapping[str, Any], refs: frozenset[str]) -> set[str]:
    transactions = {t["transactionId"] for t in snapshot.get("transactions", []) if t.get("externalRef") in refs}
    sources = {s["id"] for s in snapshot.get("sourceDocuments", []) if s.get("externalRef") in refs}
    return transactions | sources


def _match(findings: Sequence[Finding], case: Mapping[str, Any]) -> Finding | None:
    for finding in findings:
        if (
            str(finding.type) == case["expected_type"]
            and list(finding.account_codes) == list(case["expected_accounts"])
            and finding.amount_minor == case["expected_amount_minor"]
        ):
            return finding
    return None


def live_report(snapshot: Mapping[str, Any], cases: Sequence[Mapping[str, Any]], model: RationaleModel) -> dict[str, Any]:
    findings = scan(snapshot)
    bugs = [case for case in cases if case["expected_type"] is not None]
    clean_ids = _ids_for_refs(snapshot, CLEAN_IDS)
    false_findings = sum(
        1 for f in findings if (set(f.transaction_ids) | set(f.source_document_ids)) & clean_ids
    )

    rows: list[dict[str, Any]] = []
    matched = 0
    for case in bugs:
        found = _match(findings, case)
        if found is None:
            rows.append(
                {"id": case["id"], "type": case["expected_type"], "faithful": False, "source": "template",
                 "guardrailOk": True, "error": "NO_FINDING"}
            )
            continue
        matched += 1
        finding = found.to_dict()
        raw = ""
        error: str | None = None
        try:
            raw = model.rationale(finding)
        except Exception as err:  # noqa: BLE001 - any model failure is a miss, recorded by name only
            raw = ""
            error = getattr(model, "last_stop_reason", None) or type(err).__name__
        raw = raw if isinstance(raw, str) else ""
        is_faithful = bool(raw.strip()) and faithful(raw, finding)
        use_model = bool(raw.strip()) and not other_amounts(raw, finding)
        stored = raw if use_model else template(finding)
        rows.append(
            {
                "id": case["id"],
                "type": finding["type"],
                "faithful": is_faithful,
                "source": "model" if use_model else "template",
                "guardrailOk": not other_amounts(stored, finding),
                "error": error,
            }
        )

    total = len(bugs)
    return {
        "modelId": model_id_of(model),
        "scannerRecall": matched / total if total else 0.0,
        "cleanFalseFindings": false_findings,
        "explanationFaithfulness": {"passed": sum(1 for r in rows if r["faithful"]), "total": total},
        "guardrailPass": sum(1 for r in rows if r["guardrailOk"]) / total if total else 0.0,
        "cases": rows,
    }
