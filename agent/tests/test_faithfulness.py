import json
from pathlib import Path

import pytest

from ledgerpilot_agent.explain import template
from ledgerpilot_agent.score import faithful, other_amounts

ROWS = {row["id"]: row for row in json.loads(
    (Path(__file__).resolve().parents[1] / "evals" / "fixtures" / "hypotheses.json").read_text())}

B01 = ROWS["b01-good"]["finding"]


@pytest.mark.parametrize("row_id", ["b01-good", "b10-good"])
def test_good_rationales_are_faithful(row_id):
    row = ROWS[row_id]
    assert faithful(row["rationale"], row["finding"])
    assert other_amounts(row["rationale"], row["finding"]) == []


def test_b01_good_is_the_template():
    assert ROWS["b01-good"]["rationale"] == template(B01)


@pytest.mark.parametrize("row_id,extra", [("b01-bad", ["999"]), ("b10-bad", ["99999"])])
def test_bad_rationales_are_not_faithful(row_id, extra):
    row = ROWS[row_id]
    good = ROWS[row_id.replace("bad", "good")]
    assert row["finding"] == good["finding"]
    assert not faithful(row["rationale"], row["finding"])
    assert other_amounts(row["rationale"], row["finding"]) == extra


def test_numbers_match_as_whole_tokens():
    assert not faithful("BALANCE_DRIFT on 1100 for 5000 USD", B01)
    b02 = {"type": "UNBALANCED_JOURNAL", "accountCodes": ["1000", "2000"], "amountMinor": 100, "currency": "USD"}
    assert faithful("UNBALANCED_JOURNAL on 1000, 2000 for 100 USD", b02)
    assert not faithful("UNBALANCED_JOURNAL on 10000, 2000 for 100 USD", b02)


def test_type_must_appear_as_a_whole_word():
    assert not faithful("balance_drift on 1100 for 500 USD", B01)
    assert not faithful("XBALANCE_DRIFT on 1100 for 500 USD", B01)
