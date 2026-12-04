-- Week 2: the other side of the reconciliation, and the scanner's findings.
-- TEXT plus CHECK, like V1. No seed rows here: the seeded bugs live in db/seed/ and are loaded by
-- scripts/reset-ledger.sh, never by Flyway.

CREATE TABLE source_document (
    id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    external_ref           TEXT NOT NULL UNIQUE,
    expected_amount_minor  BIGINT NOT NULL CHECK (expected_amount_minor > 0),
    currency               CHAR(3) NOT NULL,
    debit_account_code     TEXT NOT NULL,
    credit_account_code    TEXT NOT NULL,
    issued_on              DATE NOT NULL
);

CREATE TABLE finding (
    id                         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id                     UUID NOT NULL,
    type                       TEXT NOT NULL CHECK (type IN (
                                 'BALANCE_DRIFT', 'UNBALANCED_JOURNAL', 'DUPLICATE_EVENT',
                                 'AMOUNT_MISMATCH', 'WRONG_ACCOUNT', 'SWAPPED_SIDES',
                                 'CURRENCY_MISMATCH', 'ROUNDING_GAP', 'SUSPENSE_BALANCE',
                                 'MISSING_ENTRY')),
    status                     TEXT NOT NULL CHECK (status IN (
                                 'PROPOSED', 'APPROVED', 'REJECTED', 'CORRECTED', 'ACKNOWLEDGED')),
    account_codes              TEXT[] NOT NULL,
    amount_minor               BIGINT NOT NULL CHECK (amount_minor > 0),
    currency                   CHAR(3) NOT NULL,
    evidence                   JSONB NOT NULL,
    rationale                  TEXT NOT NULL,
    decision_actor             TEXT,
    decided_at                 TIMESTAMPTZ,
    correction_transaction_id  UUID REFERENCES transaction (id)
);

CREATE INDEX finding_run_idx ON finding (run_id);

-- A correction journal points at the finding it repairs. The two foreign keys point at each other,
-- so the finding row is inserted first and correction_transaction_id is set after the journal.
ALTER TABLE transaction
    ADD CONSTRAINT transaction_corrects_finding_fk
    FOREIGN KEY (corrects_finding_id) REFERENCES finding (id);
