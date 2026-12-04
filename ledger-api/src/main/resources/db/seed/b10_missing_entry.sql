-- MISSING_ENTRY: a source document with no journal at all.
-- Loaded by scripts/reset-ledger.sh, never by Flyway.

BEGIN;

INSERT INTO source_document (id, external_ref, expected_amount_minor, currency,
                             debit_account_code, credit_account_code, issued_on)
VALUES ('20000000-0000-4000-8000-000000000010', 'b10', 12000, 'USD', '2000', '1000', date '2026-12-02');

COMMIT;
