"""The reconciliation graph: load_snapshot -> scan -> explain -> propose -> apply -> summarize.

The graph is compiled with ``interrupt_before=["apply"]``, so every run stops after proposing.
A person records decisions through the API, then resumes the thread. ``apply`` asks the API for
each finding's status and acts only on APPROVED; nothing in graph state can stand in for that,
and the correction request carries no amount.
"""

from __future__ import annotations

import uuid
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

import ledgerpilot_agent.scan as scan_mod
from ledgerpilot_agent.explain import explain
from ledgerpilot_agent.model import RationaleModel
from ledgerpilot_agent.tools import LedgerApiError, LedgerClient


class RunState(TypedDict, total=False):
    run_id: str
    snapshot: dict[str, Any] | None
    findings: list[dict[str, Any]]
    rationales: list[str]
    proposed: list[str]
    applied: list[dict[str, Any]]
    summary: dict[str, int]
    # Never read by apply. Present so a test can show that writing them changes nothing.
    decision: str | None
    amountMinor: int | None


def build_graph(client: LedgerClient, checkpointer: Any, model: RationaleModel | None = None):
    def load_snapshot(state: RunState) -> RunState:
        return {"run_id": state.get("run_id") or str(uuid.uuid4()), "snapshot": client.get_snapshot()}

    def scan(state: RunState) -> RunState:
        findings = [finding.to_dict() for finding in scan_mod.scan(state["snapshot"] or {})]
        # The snapshot has served its purpose; keep it out of the checkpoint from here on.
        return {"findings": findings, "snapshot": None}

    def explain_node(state: RunState) -> RunState:
        return {"rationales": [explain(finding, model) for finding in state["findings"]]}

    def propose(state: RunState) -> RunState:
        ids = [
            client.propose_finding(state["run_id"], finding, rationale)["findingId"]
            for finding, rationale in zip(state["findings"], state["rationales"], strict=True)
        ]
        return {"proposed": ids}

    def apply(state: RunState) -> RunState:
        applied = []
        for finding_id in state.get("proposed", []):
            status = client.get_finding(finding_id)["status"]
            if status != "APPROVED":
                applied.append({"findingId": finding_id, "outcome": status})
                continue
            try:
                result = client.correct(finding_id)
                applied.append({"findingId": finding_id, "outcome": result.get("status", "CORRECTED")})
            except LedgerApiError as error:
                applied.append({"findingId": finding_id, "outcome": error.code or str(error.status_code)})
        return {"applied": applied}

    def summarize(state: RunState) -> RunState:
        counts: dict[str, int] = {"proposed": len(state.get("proposed", []))}
        for row in state.get("applied", []):
            counts[row["outcome"]] = counts.get(row["outcome"], 0) + 1
        return {"summary": counts}

    graph = StateGraph(RunState)
    graph.add_node("load_snapshot", load_snapshot)
    graph.add_node("scan", scan)
    graph.add_node("explain", explain_node)
    graph.add_node("propose", propose)
    graph.add_node("apply", apply)
    graph.add_node("summarize", summarize)
    graph.add_edge(START, "load_snapshot")
    graph.add_edge("load_snapshot", "scan")
    graph.add_edge("scan", "explain")
    graph.add_edge("explain", "propose")
    graph.add_edge("propose", "apply")
    graph.add_edge("apply", "summarize")
    graph.add_edge("summarize", END)
    return graph.compile(checkpointer=checkpointer, interrupt_before=["apply"])
