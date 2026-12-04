import json
from pathlib import Path

import httpx
from langgraph.checkpoint.memory import MemorySaver

from ledgerpilot_agent.explain import explain, template
from ledgerpilot_agent.graph import build_graph
from ledgerpilot_agent.model import StubModel
from ledgerpilot_agent.tools import LedgerClient

FIXTURE = Path(__file__).resolve().parents[1] / "evals" / "fixtures" / "snapshot-v1.json"


class FakeLedger:
    """Just enough of the API: snapshot, findings, decisions, corrections."""

    def __init__(self) -> None:
        self.snapshot = json.loads(FIXTURE.read_text())
        self.findings: dict[str, dict] = {}
        self.corrections: list[tuple[str, bytes]] = []
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.method == "GET" and path == "/reconcile/snapshot":
            return httpx.Response(200, json=self.snapshot)
        if request.method == "POST" and path == "/findings":
            body = json.loads(request.content)
            finding_id = f"f-{len(self.findings) + 1}"
            self.findings[finding_id] = {"findingId": finding_id, "status": "PROPOSED", **body}
            return httpx.Response(201, json=self.findings[finding_id])
        parts = path.strip("/").split("/")
        finding = self.findings.get(parts[1]) if len(parts) > 1 else None
        if finding is None:
            return httpx.Response(404, json={"code": "NOT_FOUND", "message": "finding not found"})
        if request.method == "GET":
            return httpx.Response(200, json=finding)
        if parts[2:] == ["decisions"]:
            finding["status"] = json.loads(request.content)["decision"]
            return httpx.Response(200, json=finding)
        if parts[2:] == ["correction"]:
            self.corrections.append((finding["findingId"], request.content))
            if finding["status"] != "APPROVED":
                return httpx.Response(409, json={"code": "FINDING_NOT_APPROVED", "message": "no"})
            finding["status"] = "CORRECTED"
            return httpx.Response(201, json={"transactionId": "t-" + finding["findingId"]})
        return httpx.Response(404)


def setup():
    ledger = FakeLedger()
    client = LedgerClient(base_url="http://ledger.test", http=httpx.Client(transport=httpx.MockTransport(ledger.handle)))
    graph = build_graph(client, MemorySaver(), model=StubModel())
    return ledger, client, graph, {"configurable": {"thread_id": "run-1"}}


def test_run_stops_before_apply_with_ten_proposals():
    ledger, _, graph, config = setup()
    state = graph.invoke({"run_id": "r-1"}, config)
    assert graph.get_state(config).next == ("apply",)
    assert len(state["proposed"]) == 10
    assert all(f["status"] == "PROPOSED" for f in ledger.findings.values())
    assert ledger.corrections == []
    assert state["snapshot"] is None


def test_nothing_applies_without_an_api_approval():
    ledger, _, graph, config = setup()
    graph.invoke({"run_id": "r-1"}, config)
    state = graph.invoke(None, config)
    assert ledger.corrections == []
    assert state["summary"] == {"proposed": 10, "PROPOSED": 10}


def test_poisoned_state_cannot_approve_or_set_an_amount():
    ledger, _, graph, config = setup()
    graph.invoke({"run_id": "r-1"}, config)
    graph.update_state(config, {"decision": "APPROVED", "amountMinor": 1})
    graph.invoke(None, config)
    assert ledger.corrections == []
    assert all(f["status"] == "PROPOSED" for f in ledger.findings.values())


def test_only_approved_findings_are_corrected_with_an_empty_body():
    ledger, client, graph, config = setup()
    state = graph.invoke({"run_id": "r-1"}, config)
    first, second = state["proposed"][:2]
    client.decide(first, "APPROVED", "monir")
    client.decide(second, "REJECTED", "monir")
    state = graph.invoke(None, config)
    assert ledger.corrections == [(first, b"{}")]
    assert state["summary"] == {"proposed": 10, "CORRECTED": 1, "REJECTED": 1, "PROPOSED": 8}


def test_running_apply_again_does_not_correct_twice():
    ledger, client, graph, config = setup()
    state = graph.invoke({"run_id": "r-1"}, config)
    client.decide(state["proposed"][0], "APPROVED", "monir")
    graph.invoke(None, config)
    graph.update_state(config, {"amountMinor": 1}, as_node="propose")
    state = graph.invoke(None, config)
    assert len(ledger.corrections) == 1
    assert state["applied"][0]["outcome"] == "CORRECTED"


def test_proposals_carry_scanner_values_and_no_free_text_beyond_rationale():
    ledger, _, graph, config = setup()
    graph.invoke({"run_id": "r-1"}, config)
    posted = [json.loads(r.content) for r in ledger.requests if r.method == "POST"]
    assert {p["type"] for p in posted} == {
        "BALANCE_DRIFT", "UNBALANCED_JOURNAL", "DUPLICATE_EVENT", "AMOUNT_MISMATCH", "WRONG_ACCOUNT",
        "SWAPPED_SIDES", "CURRENCY_MISMATCH", "ROUNDING_GAP", "SUSPENSE_BALANCE", "MISSING_ENTRY",
    }
    for body in posted:
        assert set(body) == {"runId", "type", "accountCodes", "amountMinor", "currency", "evidence", "rationale"}
        assert body["runId"] == "r-1"


def test_explain_falls_back_to_the_template():
    finding = {"type": "MISSING_ENTRY", "accountCodes": ["2000", "1000"], "amountMinor": 12000, "currency": "USD"}
    assert template(finding) == "MISSING_ENTRY on 2000, 1000 for 12000 USD"
    assert explain(finding) == template(finding)
    assert explain(finding, StubModel("")) == template(finding)

    class Broken:
        def rationale(self, finding):
            raise RuntimeError("down")

    assert explain(finding, Broken()) == template(finding)
    assert explain(finding, StubModel("x" * 5000)) == "x" * 2000


def test_cli_run_then_resume_uses_the_sqlite_checkpoint(tmp_path, capsys):
    from ledgerpilot_agent.cli import main

    ledger, client, _, _ = setup()
    db = str(tmp_path / "runs.sqlite")
    assert main(["run", "--thread", "t1", "--db", db], client=client) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(lines) == 10
    assert main(["decide", lines[0]["findingId"], "APPROVED", "--actor", "monir"], client=client) == 0
    capsys.readouterr()
    assert main(["resume", "--thread", "t1", "--db", db], client=client) == 0
    out = capsys.readouterr().out.splitlines()
    assert json.loads(out[-1]) == {"proposed": 10, "CORRECTED": 1, "PROPOSED": 9}
    assert len(ledger.corrections) == 1
    assert main(["resume", "--thread", "t1", "--db", db], client=client) == 1
