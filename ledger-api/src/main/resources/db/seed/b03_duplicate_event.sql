-- DUPLICATE_EVENT: one source document, two balanced journals with the same external_ref
-- under two different idempotency keys.
-- Loaded by scripts/reset-ledger.sh, never by Flyway.

BEGIN;

INSERT INTO source_document (id, external_ref, expected_amount_minor, currency,
                             debit_account_code, credit_account_code, issued_on)
VALUES ('20000000-0000-4000-8000-000000000003', 'b03', 30000, 'USD', '1100', '4000', date '2026-12-02');

INSERT INTO transaction (id, idempotency_key, external_ref, description, occurred_at)
VALUES ('10000000-0000-4000-8000-000000000031', 'seed-b03-a', 'b03', 'b03', timestamptz '2026-12-02 08:30:00+00');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000031',
    (SELECT id FROM account WHERE code = '1100'),
    'DEBIT', 30000, 'USD');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000031',
    (SELECT id FROM account WHERE code = '4000'),
    'CREDIT', 30000, 'USD');

UPDATE account_balance
SET debit_minor = debit_minor + 30000
WHERE account_id = (SELECT id FROM account WHERE code = '1100');

UPDATE account_balance
SET credit_minor = credit_minor + 30000
WHERE account_id = (SELECT id FROM account WHERE code = '4000');

INSERT INTO transaction (id, idempotency_key, external_ref, description, occurred_at)
VALUES ('10000000-0000-4000-8000-000000000032', 'seed-b03-b', 'b03', 'b03', timestamptz '2026-12-02 08:30:00+00');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000032',
    (SELECT id FROM account WHERE code = '1100'),
    'DEBIT', 30000, 'USD');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000032',
    (SELECT id FROM account WHERE code = '4000'),
    'CREDIT', 30000, 'USD');

UPDATE account_balance
SET debit_minor = debit_minor + 30000
WHERE account_id = (SELECT id FROM account WHERE code = '1100');

UPDATE account_balance
SET credit_minor = credit_minor + 30000
WHERE account_id = (SELECT id FROM account WHERE code = '4000');

COMMIT;
