-- CURRENCY_MISMATCH: equal numbers, USD debit and EUR credit. The API would return 422.
-- Balances follow the postings.
-- Loaded by scripts/reset-ledger.sh, never by Flyway.

BEGIN;

INSERT INTO transaction (id, idempotency_key, external_ref, description, occurred_at)
VALUES ('10000000-0000-4000-8000-000000000007', 'seed-b07', 'b07', 'b07', timestamptz '2026-12-02 08:30:00+00');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000007',
    (SELECT id FROM account WHERE code = '5000'),
    'DEBIT', 75000, 'USD');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000007',
    (SELECT id FROM account WHERE code = '2000'),
    'CREDIT', 75000, 'EUR');

UPDATE account_balance
SET debit_minor = debit_minor + 75000
WHERE account_id = (SELECT id FROM account WHERE code = '5000');

UPDATE account_balance
SET credit_minor = credit_minor + 75000
WHERE account_id = (SELECT id FROM account WHERE code = '2000');

COMMIT;
