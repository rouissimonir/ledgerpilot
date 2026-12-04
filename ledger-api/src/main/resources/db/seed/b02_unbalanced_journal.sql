-- UNBALANCED_JOURNAL: debit 1000 on cash, credit 900 on payables. The API would return 422.
-- Balances follow the postings, so the only break is the journal itself.
-- Loaded by scripts/reset-ledger.sh, never by Flyway.

BEGIN;

INSERT INTO transaction (id, idempotency_key, external_ref, description, occurred_at)
VALUES ('10000000-0000-4000-8000-000000000002', 'seed-b02', 'b02', 'b02', timestamptz '2026-12-02 08:30:00+00');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000002',
    (SELECT id FROM account WHERE code = '1000'),
    'DEBIT', 1000, 'USD');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000002',
    (SELECT id FROM account WHERE code = '2000'),
    'CREDIT', 900, 'USD');

UPDATE account_balance
SET debit_minor = debit_minor + 1000
WHERE account_id = (SELECT id FROM account WHERE code = '1000');

UPDATE account_balance
SET credit_minor = credit_minor + 900
WHERE account_id = (SELECT id FROM account WHERE code = '2000');

COMMIT;
