-- Clean control: one source document and the matching journal.
-- Loaded by scripts/reset-ledger.sh, never by Flyway.

BEGIN;

INSERT INTO source_document (id, external_ref, expected_amount_minor, currency,
                             debit_account_code, credit_account_code, issued_on)
VALUES ('20000000-0000-4000-8000-0000000000c3', 'c03', 8800, 'USD', '1000', '3000', date '2026-12-02');

INSERT INTO transaction (id, idempotency_key, external_ref, description, occurred_at)
VALUES ('10000000-0000-4000-8000-0000000000c3', 'seed-c03', 'c03', 'c03', timestamptz '2026-12-02 08:30:00+00');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-0000000000c3',
    (SELECT id FROM account WHERE code = '1000'),
    'DEBIT', 8800, 'USD');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-0000000000c3',
    (SELECT id FROM account WHERE code = '3000'),
    'CREDIT', 8800, 'USD');

UPDATE account_balance
SET debit_minor = debit_minor + 8800
WHERE account_id = (SELECT id FROM account WHERE code = '1000');

UPDATE account_balance
SET credit_minor = credit_minor + 8800
WHERE account_id = (SELECT id FROM account WHERE code = '3000');

COMMIT;
