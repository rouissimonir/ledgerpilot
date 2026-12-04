import copy
import json
from collections import Counter
from pathlib import Path

import pytest
import yaml

from ledgerpilot_agent.scan import TYPE_ORDER, FindingType, scan

AGENT = Path(__file__).resolve().parents[1]
FIXTURE = AGENT / "evals" / "fixtures" / "snapshot-v1.json"
CASES = AGENT / "evals" / "dataset" / "v1" / "cases.yaml"

CLEAN_REFS = {"c01", "c02", "c03"}
FIGURE_TYPES = {FindingType.AMOUNT_MISMATCH, FindingType.ROUNDING_GAP}
FORBIDDEN_KEYS = {"description", "memo", "name", "rationale", "prompt"}
CONTRACT_KEYS = {
    "balances", "transactions", "sourceDocuments",
    "accountCode", "debitMinor", "creditMinor",
    "transactionId", "externalRef", "occurredAt", "postings", "side", "amountMinor", "currency",
    "id", "expectedAmountMinor", "debitAccountCode", "creditAccountCode", "issuedOn",
}


@pytest.fixture(scope="module")
def snapshot():
    return json.loads(FIXTURE.read_text())


@pytest.fixture(scope="module")
def cases():
    return yaml.safe_load(CASES.read_text())


@pytest.fixture(scope="module")
def findings(snapshot):
    return scan(snapshot)


def ids_for_refs(snapshot, refs):
    txn_ids = {t["transactionId"] for t in snapshot["transactions"] if t["externalRef"] in refs}
    source_ids = {s["id"] for s in snapshot["sourceDocuments"] if s["externalRef"] in refs}
    return txn_ids, source_ids


def test_scan_matches_cases_yaml(findings, cases):
    bugs = [c for c in cases if c["expected_type"] is not None]
    assert len(bugs) == 10
    counts = Counter(f.type for f in findings)
    assert counts == Counter({t: 1 for t in FindingType}), "exactly one finding per closed type"
    for case in bugs:
        [finding] = [f for f in findings if f.type == case["expected_type"]]
        assert list(finding.account_codes) == case["expected_accounts"], case["id"]
        assert finding.amount_minor == case["expected_amount_minor"], case["id"]


def test_each_bug_cites_its_own_case(findings, snapshot, cases):
    for case in cases:
        if case["expected_type"] is None:
            continue
        [finding] = [f for f in findings if f.type == case["expected_type"]]
        txn_ids, source_ids = ids_for_refs(snapshot, {case["id"]})
        if finding.type is FindingType.BALANCE_DRIFT:
            assert finding.transaction_ids == () and finding.source_document_ids == ()
        else:
            cited = set(finding.transaction_ids) | set(finding.source_document_ids)
            assert cited and cited <= txn_ids | source_ids, case["id"]


def test_clean_cases_c01_c03_produce_no_findings(findings, snapshot):
    txn_ids, source_ids = ids_for_refs(snapshot, CLEAN_REFS)
    for finding in findings:
        assert not set(finding.transaction_ids) & txn_ids
        assert not set(finding.source_document_ids) & source_ids
    assert len(findings) == 10


def test_findings_follow_closed_type_order(findings):
    assert [f.type for f in findings] == list(TYPE_ORDER)


def test_amount_mismatch_carries_both_figures(findings):
    [finding] = [f for f in findings if f.type is FindingType.AMOUNT_MISMATCH]
    assert finding.expected_amount_minor == 10000
    assert finding.actual_amount_minor == 1000000
    assert finding.amount_minor == 990000


def test_rounding_gap_carries_both_figures(findings):
    [finding] = [f for f in findings if f.type is FindingType.ROUNDING_GAP]
    assert finding.expected_amount_minor == 10000
    assert finding.actual_amount_minor == 9999
    assert finding.amount_minor == 1


def test_other_types_leave_figures_empty(findings):
    for finding in findings:
        if finding.type not in FIGURE_TYPES:
            assert finding.expected_amount_minor is None
            assert finding.actual_amount_minor is None


def test_b03_pair_checks_stay_quiet(findings):
    b03_source = "20000000-0000-4000-8000-000000000003"
    citing = [f for f in findings if b03_source in f.source_document_ids]
    assert [f.type for f in citing] == [FindingType.DUPLICATE_EVENT]
    [duplicate] = citing
    assert duplicate.transaction_ids == (
        "10000000-0000-4000-8000-000000000031",
        "10000000-0000-4000-8000-000000000032",
    )


def test_currency_mismatch_is_not_also_unbalanced(findings):
    b07 = "10000000-0000-4000-8000-000000000007"
    assert [f.type for f in findings if b07 in f.transaction_ids] == [FindingType.CURRENCY_MISMATCH]


def test_suspense_finding_is_the_posting_net(findings):
    [finding] = [f for f in findings if f.type is FindingType.SUSPENSE_BALANCE]
    assert finding.transaction_ids == ("10000000-0000-4000-8000-000000000009",)
    assert not [f for f in findings if f.type is FindingType.BALANCE_DRIFT and f.account_codes == ("9999",)]


def test_balance_drift_uses_the_whole_account_sum(snapshot):
    # Fix the 500 and nothing drifts, even though 1100 is shared with five other cases.
    fixed = copy.deepcopy(snapshot)
    for row in fixed["balances"]:
        if row["accountCode"] == "1100":
            row["debitMinor"] -= 500
    assert not [f for f in scan(fixed) if f.type is FindingType.BALANCE_DRIFT]


def test_one_unit_over_the_source_is_not_a_pair_finding(snapshot):
    over = copy.deepcopy(snapshot)
    for txn in over["transactions"]:
        if txn["externalRef"] == "c01":
            for posting in txn["postings"]:
                posting["amountMinor"] += 1
    for row in over["balances"]:
        if row["accountCode"] == "1100":
            row["debitMinor"] += 1
        if row["accountCode"] == "4000":
            row["creditMinor"] += 1
    assert len(scan(over)) == 10


def test_scan_is_deterministic_and_pure(snapshot):
    before = copy.deepcopy(snapshot)
    first = scan(snapshot)
    shuffled = copy.deepcopy(snapshot)
    shuffled["transactions"].reverse()
    shuffled["sourceDocuments"].reverse()
    assert scan(snapshot) == first
    assert scan(shuffled) == first
    assert snapshot == before


def test_snapshot_allowlist_has_no_free_text(snapshot):
    def keys(node):
        if isinstance(node, dict):
            for key, value in node.items():
                yield key
                yield from keys(value)
        elif isinstance(node, list):
            for item in node:
                yield from keys(item)

    found = set(keys(snapshot))
    assert found <= CONTRACT_KEYS
    assert not found & FORBIDDEN_KEYS


def test_finding_dict_has_ids_and_minor_units_only(findings):
    for finding in findings:
        data = finding.to_dict()
        assert set(data) == {"type", "accountCodes", "amountMinor", "currency", "evidence"}
        assert set(data["evidence"]) <= {"transactionIds", "sourceDocumentIds", "expectedAmountMinor", "actualAmountMinor"}
        assert isinstance(data["amountMinor"], int) and data["amountMinor"] > 0


@pytest.mark.parametrize("bad", [True, 10.5, "100"])
def test_non_integer_amounts_are_rejected(snapshot, bad):
    broken = copy.deepcopy(snapshot)
    broken["transactions"][0]["postings"][0]["amountMinor"] = bad
    with pytest.raises(ValueError):
        scan(broken)


def test_unknown_side_is_rejected(snapshot):
    broken = copy.deepcopy(snapshot)
    broken["transactions"][0]["postings"][0]["side"] = "debit"
    with pytest.raises(ValueError):
        scan(broken)


def test_empty_ledger_has_no_findings():
    assert scan({"balances": [], "transactions": [], "sourceDocuments": []}) == []
