"""Deterministic reconciliation checks.

``scan(snapshot)`` reads the JSON from ``GET /reconcile/snapshot`` and returns one finding per
break. It is pure: no I/O, no model, no clock, and it never mutates the snapshot. The model only
explains what this module already found; it never adds a finding or changes an amount.

Account-code order on a finding is meaningful, not alphabetical. For a pair it is
debit-then-credit, which is the journal the correction endpoint will post:

- MISSING_ENTRY, SWAPPED_SIDES, ROUNDING_GAP, AMOUNT_MISMATCH: the source pair (debit, credit).
- WRONG_ACCOUNT: (account that should have been used, account that was used) when the debit
  side is wrong; (account that was used, account that should have been used) when the credit
  side is wrong. Either way index 0 is the reclass debit and index 1 the reclass credit.
- UNBALANCED_JOURNAL, DUPLICATE_EVENT, CURRENCY_MISMATCH: the journal's debit codes, then its
  credit codes.
- BALANCE_DRIFT and SUSPENSE_BALANCE: the one account.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping


class FindingType(StrEnum):
    BALANCE_DRIFT = "BALANCE_DRIFT"
    UNBALANCED_JOURNAL = "UNBALANCED_JOURNAL"
    DUPLICATE_EVENT = "DUPLICATE_EVENT"
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
    WRONG_ACCOUNT = "WRONG_ACCOUNT"
    SWAPPED_SIDES = "SWAPPED_SIDES"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    ROUNDING_GAP = "ROUNDING_GAP"
    SUSPENSE_BALANCE = "SUSPENSE_BALANCE"
    MISSING_ENTRY = "MISSING_ENTRY"


TYPE_ORDER: tuple[FindingType, ...] = tuple(FindingType)
SUSPENSE_CODE = "9999"
SUSPENSE_OFFSET_CODE = "3000"
DEFAULT_CURRENCY = "USD"
SIDES = ("DEBIT", "CREDIT")


@dataclass(frozen=True, slots=True)
class Finding:
    type: FindingType
    account_codes: tuple[str, ...]
    amount_minor: int
    currency: str
    transaction_ids: tuple[str, ...]
    source_document_ids: tuple[str, ...]
    expected_amount_minor: int | None = None
    actual_amount_minor: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """The JSON shape stored on a finding row: ids and minor units, no free text."""
        evidence: dict[str, Any] = {
            "transactionIds": list(self.transaction_ids),
            "sourceDocumentIds": list(self.source_document_ids),
        }
        if self.expected_amount_minor is not None:
            evidence["expectedAmountMinor"] = self.expected_amount_minor
        if self.actual_amount_minor is not None:
            evidence["actualAmountMinor"] = self.actual_amount_minor
        return {
            "type": str(self.type),
            "accountCodes": list(self.account_codes),
            "amountMinor": self.amount_minor,
            "currency": self.currency,
            "evidence": evidence,
        }


@dataclass(frozen=True, slots=True)
class Posting:
    account_code: str
    side: str
    amount_minor: int
    currency: str


@dataclass(frozen=True, slots=True)
class Txn:
    transaction_id: str
    external_ref: str | None
    occurred_at: str
    postings: tuple[Posting, ...]

    @property
    def debit_sum(self) -> int:
        return sum(p.amount_minor for p in self.postings if p.side == "DEBIT")

    @property
    def credit_sum(self) -> int:
        return sum(p.amount_minor for p in self.postings if p.side == "CREDIT")

    @property
    def currencies(self) -> frozenset[str]:
        return frozenset(p.currency for p in self.postings)

    def codes(self, side: str) -> tuple[str, ...]:
        return tuple(sorted({p.account_code for p in self.postings if p.side == side}))

    @property
    def ordered_codes(self) -> tuple[str, ...]:
        debit = self.codes("DEBIT")
        return debit + tuple(c for c in self.codes("CREDIT") if c not in debit)

    @property
    def debit_currency(self) -> str:
        for p in self.postings:
            if p.side == "DEBIT":
                return p.currency
        return self.postings[0].currency if self.postings else DEFAULT_CURRENCY


@dataclass(frozen=True, slots=True)
class Source:
    id: str
    external_ref: str
    expected_amount_minor: int
    currency: str
    debit_account_code: str
    credit_account_code: str


@dataclass(frozen=True, slots=True)
class Books:
    stored: dict[str, tuple[int, int]]
    posting_sums: dict[str, tuple[int, int]]
    posting_currencies: dict[str, frozenset[str]]
    transactions: tuple[Txn, ...]
    sources: tuple[Source, ...]
    by_ref: dict[str, tuple[Txn, ...]] = field(default_factory=dict)


def _int(value: Any, name: str) -> int:
    # bool is an int subclass in Python; a true/false amount is a broken snapshot, not 1/0.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer number of minor units")
    return value


def _side(value: Any) -> str:
    if value not in SIDES:
        raise ValueError("side must be DEBIT or CREDIT")
    return value


def index_snapshot(snapshot: Mapping[str, Any]) -> Books:
    stored = {
        row["accountCode"]: (_int(row["debitMinor"], "debitMinor"), _int(row["creditMinor"], "creditMinor"))
        for row in snapshot.get("balances", [])
    }
    transactions = tuple(
        Txn(
            transaction_id=t["transactionId"],
            external_ref=t.get("externalRef"),
            occurred_at=t.get("occurredAt", ""),
            postings=tuple(
                Posting(
                    account_code=p["accountCode"],
                    side=_side(p["side"]),
                    amount_minor=_int(p["amountMinor"], "amountMinor"),
                    currency=p["currency"],
                )
                for p in t.get("postings", [])
            ),
        )
        for t in snapshot.get("transactions", [])
    )
    sources = tuple(
        Source(
            id=s["id"],
            external_ref=s["externalRef"],
            expected_amount_minor=_int(s["expectedAmountMinor"], "expectedAmountMinor"),
            currency=s["currency"],
            debit_account_code=s["debitAccountCode"],
            credit_account_code=s["creditAccountCode"],
        )
        for s in snapshot.get("sourceDocuments", [])
    )

    # Sums ignore currency, exactly like account_balance, which has no currency column.
    sums: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    currencies: dict[str, set[str]] = defaultdict(set)
    by_ref: dict[str, list[Txn]] = defaultdict(list)
    for txn in transactions:
        for p in txn.postings:
            sums[p.account_code][0 if p.side == "DEBIT" else 1] += p.amount_minor
            currencies[p.account_code].add(p.currency)
        if txn.external_ref is not None:
            by_ref[txn.external_ref].append(txn)

    return Books(
        stored=stored,
        posting_sums={code: (d, c) for code, (d, c) in sums.items()},
        posting_currencies={code: frozenset(cs) for code, cs in currencies.items()},
        transactions=transactions,
        sources=sources,
        by_ref={ref: tuple(txns) for ref, txns in by_ref.items()},
    )


def _account_currency(books: Books, code: str) -> str:
    currencies = books.posting_currencies.get(code, frozenset())
    return next(iter(currencies)) if len(currencies) == 1 else DEFAULT_CURRENCY


def check_balance_drift(books: Books) -> list[Finding]:
    findings = []
    for code in sorted(set(books.stored) | set(books.posting_sums)):
        stored_debit, stored_credit = books.stored.get(code, (0, 0))
        sum_debit, sum_credit = books.posting_sums.get(code, (0, 0))
        drift = abs(stored_debit - sum_debit) + abs(stored_credit - sum_credit)
        if drift > 0:
            findings.append(Finding(FindingType.BALANCE_DRIFT, (code,), drift, _account_currency(books, code), (), ()))
    return findings


def check_unbalanced_journal(books: Books) -> list[Finding]:
    findings = []
    for txn in books.transactions:
        gap = abs(txn.debit_sum - txn.credit_sum)
        if gap > 0:
            currency = next(iter(txn.currencies)) if len(txn.currencies) == 1 else txn.debit_currency
            findings.append(
                Finding(FindingType.UNBALANCED_JOURNAL, txn.ordered_codes, gap, currency, (txn.transaction_id,), ())
            )
    return findings


def _sources_by_ref(books: Books) -> dict[str, Source]:
    return {s.external_ref: s for s in books.sources}


def check_duplicate_event(books: Books) -> list[Finding]:
    sources = _sources_by_ref(books)
    findings = []
    for ref, txns in books.by_ref.items():
        if len(txns) < 2:
            continue
        extra = max(txns, key=lambda t: (t.occurred_at, t.transaction_id))
        source_ids = (sources[ref].id,) if ref in sources else ()
        findings.append(
            Finding(
                FindingType.DUPLICATE_EVENT,
                extra.ordered_codes,
                extra.debit_sum,
                extra.debit_currency,
                tuple(sorted(t.transaction_id for t in txns)),
                source_ids,
            )
        )
    return findings


def check_currency_mismatch(books: Books) -> list[Finding]:
    return [
        Finding(
            FindingType.CURRENCY_MISMATCH,
            txn.ordered_codes,
            txn.debit_sum,
            txn.debit_currency,
            (txn.transaction_id,),
            (),
        )
        for txn in books.transactions
        if len(txn.currencies) > 1
    ]


def _pair_findings(books: Books) -> list[Finding]:
    """The four source-pair checks share one classification of each linked journal.

    They run only when a source has exactly one journal, that journal is balanced, and it uses
    one currency. Duplicates, unbalanced journals, and mixed currencies have their own checks,
    and a pair check on top of them would report the same break twice.
    """
    findings = []
    for source in books.sources:
        txns = books.by_ref.get(source.external_ref, ())
        if len(txns) != 1:
            continue
        txn = txns[0]
        if txn.debit_sum != txn.credit_sum or len(txn.currencies) != 1:
            continue
        lines = frozenset((p.side, p.account_code) for p in txn.postings)
        expected = frozenset({("DEBIT", source.debit_account_code), ("CREDIT", source.credit_account_code)})
        reversed_pair = frozenset({("CREDIT", source.debit_account_code), ("DEBIT", source.credit_account_code)})
        pair = (source.debit_account_code, source.credit_account_code)
        evidence = ((txn.transaction_id,), (source.id,))

        if lines == reversed_pair and source.debit_account_code != source.credit_account_code:
            findings.append(
                Finding(FindingType.SWAPPED_SIDES, pair, 2 * source.expected_amount_minor, source.currency, *evidence)
            )
            continue
        if lines != expected:
            findings.append(
                Finding(
                    FindingType.WRONG_ACCOUNT,
                    _reclass_codes(txn, source),
                    source.expected_amount_minor,
                    source.currency,
                    *evidence,
                )
            )
            continue
        gap = source.expected_amount_minor - txn.debit_sum
        if gap == 1:
            findings.append(
                Finding(
                    FindingType.ROUNDING_GAP, pair, 1, source.currency, *evidence,
                    expected_amount_minor=source.expected_amount_minor,
                    actual_amount_minor=txn.debit_sum,
                )
            )
        elif abs(gap) > 1:
            findings.append(
                Finding(
                    FindingType.AMOUNT_MISMATCH, pair, abs(gap), source.currency, *evidence,
                    expected_amount_minor=source.expected_amount_minor,
                    actual_amount_minor=txn.debit_sum,
                )
            )
    return findings


def _reclass_codes(txn: Txn, source: Source) -> tuple[str, ...]:
    debit_codes, credit_codes = txn.codes("DEBIT"), txn.codes("CREDIT")
    debit_ok = debit_codes == (source.debit_account_code,)
    credit_ok = credit_codes == (source.credit_account_code,)
    if not debit_ok and credit_ok and len(debit_codes) == 1:
        # Debit the account that should have been used, credit the one that was.
        return (source.debit_account_code, debit_codes[0])
    if debit_ok and not credit_ok and len(credit_codes) == 1:
        # Debit the account that was wrongly credited, credit the one that should have been.
        return (credit_codes[0], source.credit_account_code)
    # Both sides wrong, or several lines: report every code; a person has to split the repair.
    return tuple(dict.fromkeys(
        (source.debit_account_code, source.credit_account_code) + debit_codes + credit_codes
    ))


def check_amount_mismatch(books: Books) -> list[Finding]:
    return [f for f in _pair_findings(books) if f.type is FindingType.AMOUNT_MISMATCH]


def check_wrong_account(books: Books) -> list[Finding]:
    return [f for f in _pair_findings(books) if f.type is FindingType.WRONG_ACCOUNT]


def check_swapped_sides(books: Books) -> list[Finding]:
    return [f for f in _pair_findings(books) if f.type is FindingType.SWAPPED_SIDES]


def check_rounding_gap(books: Books) -> list[Finding]:
    return [f for f in _pair_findings(books) if f.type is FindingType.ROUNDING_GAP]


def check_suspense_balance(books: Books) -> list[Finding]:
    debit, credit = books.posting_sums.get(SUSPENSE_CODE, (0, 0))
    net = abs(debit - credit)
    if net == 0:
        return []
    txn_ids = tuple(
        sorted(t.transaction_id for t in books.transactions if any(p.account_code == SUSPENSE_CODE for p in t.postings))
    )
    return [
        Finding(
            FindingType.SUSPENSE_BALANCE,
            (SUSPENSE_CODE,),
            net,
            _account_currency(books, SUSPENSE_CODE),
            txn_ids,
            (),
        )
    ]


def check_missing_entry(books: Books) -> list[Finding]:
    return [
        Finding(
            FindingType.MISSING_ENTRY,
            (source.debit_account_code, source.credit_account_code),
            source.expected_amount_minor,
            source.currency,
            (),
            (source.id,),
        )
        for source in books.sources
        if not books.by_ref.get(source.external_ref)
    ]


CHECKS = {
    FindingType.BALANCE_DRIFT: check_balance_drift,
    FindingType.UNBALANCED_JOURNAL: check_unbalanced_journal,
    FindingType.DUPLICATE_EVENT: check_duplicate_event,
    FindingType.AMOUNT_MISMATCH: check_amount_mismatch,
    FindingType.WRONG_ACCOUNT: check_wrong_account,
    FindingType.SWAPPED_SIDES: check_swapped_sides,
    FindingType.CURRENCY_MISMATCH: check_currency_mismatch,
    FindingType.ROUNDING_GAP: check_rounding_gap,
    FindingType.SUSPENSE_BALANCE: check_suspense_balance,
    FindingType.MISSING_ENTRY: check_missing_entry,
}


def scan(snapshot: Mapping[str, Any]) -> list[Finding]:
    books = index_snapshot(snapshot)
    findings = [finding for finding_type in TYPE_ORDER for finding in CHECKS[finding_type](books)]
    rank = {t: i for i, t in enumerate(TYPE_ORDER)}
    return sorted(
        findings,
        key=lambda f: (rank[f.type], f.account_codes, f.transaction_ids, f.source_document_ids, f.amount_minor),
    )
