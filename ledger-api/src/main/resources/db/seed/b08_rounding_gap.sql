-- ROUNDING_GAP: the source says 10000, the journal posted 9999 on 1100 / 4000. 9999 is the
-- amount here, not the suspense account.
-- Loaded by scripts/reset-ledger.sh, never by Flyway.

BEGIN;

INSERT INTO source_document (id, external_ref, expected_amount_minor, currency,
                             debit_account_code, credit_account_code, issued_on)
VALUES ('20000000-0000-4000-8000-000000000008', 'b08', 10000, 'USD', '1100', '4000', date '2026-12-02');

INSERT INTO transaction (id, idempotency_key, external_ref, description, occurred_at)
VALUES ('10000000-0000-4000-8000-000000000008', 'seed-b08', 'b08', 'b08', timestamptz '2026-12-02 08:30:00+00');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000008',
    (SELECT id FROM account WHERE code = '1100'),
    'DEBIT', 9999, 'USD');

INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
VALUES (
    '10000000-0000-4000-8000-000000000008',
    (SELECT id FROM account WHERE code = '4000'),
    'CREDIT', 9999, 'USD');

UPDATE account_balance
SET debit_minor = debit_minor + 9999
WHERE account_id = (SELECT id FROM account WHERE code = '1100');

UPDATE account_balance
SET credit_minor = credit_minor + 9999
WHERE account_id = (SELECT id FROM account WHERE code = '4000');

COMMIT;
