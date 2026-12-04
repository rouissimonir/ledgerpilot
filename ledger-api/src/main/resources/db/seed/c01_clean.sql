-- Clean control: one source document and the matching journal.
-- Loaded by scripts/reset-ledger.sh, never by Flyway.

BEGIN;

INSERT INTO source_document (id, external_ref, expected_amount_minor, currency,
                             debit_account_code, credit_account_code, issued_on)
VALUES ('20000000-0000-4000-8000-0000000000c1', 'c01', 150000, 'USD', '1100', '4000', date '2026-12-02');

INSERT INTO transaction (id, idempotency_key, external_ref, description, occurred_at)
VALUES ('10000000-0000-4000-8000-0000000000c1', 'seed-c01', 'c01', 'c01', timestamptz '2026-12-02 08:30:00+00');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-0000000000c1',
    (SELECT id FROM account WHERE code = '1100'),
    'DEBIT', 150000, 'USD');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-0000000000c1',
    (SELECT id FROM account WHERE code = '4000'),
    'CREDIT', 150000, 'USD');

UPDATE account_balance
SET debit_minor = debit_minor + 150000
WHERE account_id = (SELECT id FROM account WHERE code = '1100');

UPDATE account_balance
SET credit_minor = credit_minor + 150000
WHERE account_id = (SELECT id FROM account WHERE code = '4000');

COMMIT;
