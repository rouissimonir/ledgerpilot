-- BALANCE_DRIFT: a balanced journal, then the 1100 cache is bumped by 500 with no posting.
-- Loaded by scripts/reset-ledger.sh, never by Flyway.

BEGIN;

INSERT INTO transaction (id, idempotency_key, external_ref, description, occurred_at)
VALUES ('10000000-0000-4000-8000-000000000001', 'seed-b01', 'b01', 'b01', timestamptz '2026-12-02 08:30:00+00');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000001',
    (SELECT id FROM account WHERE code = '1100'),
    'DEBIT', 20000, 'USD');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000001',
    (SELECT id FROM account WHERE code = '4000'),
    'CREDIT', 20000, 'USD');

UPDATE account_balance
SET debit_minor = debit_minor + 20000
WHERE account_id = (SELECT id FROM account WHERE code = '1100');

UPDATE account_balance
SET credit_minor = credit_minor + 20000
WHERE account_id = (SELECT id FROM account WHERE code = '4000');

-- The bug: the stored debit on 1100 is 500 above the sum of its postings.
UPDATE account_balance
SET debit_minor = debit_minor + 500
WHERE account_id = (SELECT id FROM account WHERE code = '1100');

COMMIT;
