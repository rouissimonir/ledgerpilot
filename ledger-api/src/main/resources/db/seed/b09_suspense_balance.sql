-- SUSPENSE_BALANCE: 2500 parked on suspense (9999) against owner equity, no source document.
-- Loaded by scripts/reset-ledger.sh, never by Flyway.

BEGIN;

INSERT INTO transaction (id, idempotency_key, external_ref, description, occurred_at)
VALUES ('10000000-0000-4000-8000-000000000009', 'seed-b09', 'b09', 'b09', timestamptz '2026-12-02 08:30:00+00');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000009',
    (SELECT id FROM account WHERE code = '9999'),
    'DEBIT', 2500, 'USD');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000009',
    (SELECT id FROM account WHERE code = '3000'),
    'CREDIT', 2500, 'USD');

UPDATE account_balance
SET debit_minor = debit_minor + 2500
WHERE account_id = (SELECT id FROM account WHERE code = '9999');

UPDATE account_balance
SET credit_minor = credit_minor + 2500
WHERE account_id = (SELECT id FROM account WHERE code = '3000');

COMMIT;
