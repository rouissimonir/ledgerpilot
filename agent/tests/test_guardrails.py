import json
from pathlib import Path

from ledgerpilot_agent.explain import Explanation, explain, explain_finding, template
from ledgerpilot_agent.model import StubModel
from ledgerpilot_agent.redact import redact
from ledgerpilot_agent.score import faithful

ROWS = {row["id"]: row for row in json.loads(
    (Path(__file__).resolve().parents[1] / "evals" / "fixtures" / "hypotheses.json").read_text())}


def test_a_wrong_amount_stores_the_template():
    row = ROWS["b10-bad"]
    finding = row["finding"]
    assert not faithful(row["rationale"], finding)
    assert explain(finding, StubModel(row["rationale"])) == template(finding)
    assert explain_finding(finding, StubModel(row["rationale"])) == Explanation(template(finding), "template")


def test_a_good_rationale_is_stored_as_written():
    row = ROWS["b10-good"]
    assert explain_finding(row["finding"], StubModel(row["rationale"])) == Explanation(row["rationale"], "model")


def test_a_wrong_amount_past_the_cap_still_falls_back():
    finding = ROWS["b10-good"]["finding"]
    text = "x" * 2500 + " 99999"
    assert explain(finding, StubModel(text)) == template(finding)


def test_redact_drops_free_text_at_every_level():
    record = {
        "type": "MISSING_ENTRY",
        "accountCodes": ["2000", "1000"],
        "amountMinor": 12000,
        "currency": "USD",
        "rationale": "MISSING_ENTRY on 2000 and 1000 for 12000 USD.",
        "prompt": "You explain one reconciliation finding",
        "evidence": {"transactionIds": ["t-1"], "memo": "call the vendor"},
        "transactions": [{"transactionId": "t-1", "description": "Invoice for ACME", "postings": [{"memo": "x"}]}],
    }
    assert redact(record) == {
        "type": "MISSING_ENTRY",
        "accountCodes": ["2000", "1000"],
        "amountMinor": 12000,
        "currency": "USD",
        "evidence": {"transactionIds": ["t-1"]},
        "transactions": [{"transactionId": "t-1", "postings": [{}]}],
    }
    assert record["rationale"]  # the input is not changed
