-- Verifies the seeded ledger: each of b01-b10 shows its one break, and c01-c03 are clean.
-- Raises an exception naming the failed case ids, otherwise prints one line: bad=10 good=3.
-- Reads ids, codes, sides, and minor units only. Never selects description.

CREATE TEMP TABLE seed_check (case_id TEXT PRIMARY KEY, kind TEXT NOT NULL, ok BOOLEAN NOT NULL);

CREATE TEMP VIEW posting_sums AS
SELECT a.code,
       COALESCE(sum(p.amount_minor) FILTER (WHERE p.side = 'DEBIT'), 0)  AS debit_sum,
       COALESCE(sum(p.amount_minor) FILTER (WHERE p.side = 'CREDIT'), 0) AS credit_sum
FROM account a
LEFT JOIN posting p ON p.account_id = a.id
GROUP BY a.code;

CREATE TEMP VIEW stored AS
SELECT a.code, b.debit_minor, b.credit_minor
FROM account a JOIN account_balance b ON b.account_id = a.id;

CREATE TEMP VIEW journal AS
SELECT t.id, t.external_ref,
       COALESCE(sum(p.amount_minor) FILTER (WHERE p.side = 'DEBIT'), 0)  AS debits,
       COALESCE(sum(p.amount_minor) FILTER (WHERE p.side = 'CREDIT'), 0) AS credits,
       count(DISTINCT p.currency) AS currencies,
       min(a.code) FILTER (WHERE p.side = 'DEBIT')  AS debit_code,
       max(a.code) FILTER (WHERE p.side = 'DEBIT')  AS debit_code_max,
       min(a.code) FILTER (WHERE p.side = 'CREDIT') AS credit_code,
       max(a.code) FILTER (WHERE p.side = 'CREDIT') AS credit_code_max,
       bool_or(a.code = '9999') AS touches_suspense
FROM transaction t
JOIN posting p ON p.transaction_id = t.id
JOIN account a ON a.id = p.account_id
GROUP BY t.id, t.external_ref;

DO $$
DECLARE
    failed TEXT;
BEGIN
    -- b01: only 1100's stored debit is off, by exactly 500.
    INSERT INTO seed_check VALUES ('b01', 'bad',
        (SELECT s.debit_minor - p.debit_sum = 500 AND s.credit_minor = p.credit_sum
           FROM stored s JOIN posting_sums p USING (code) WHERE code = '1100')
        AND NOT EXISTS (SELECT 1 FROM stored s JOIN posting_sums p USING (code)
                        WHERE code <> '1100'
                          AND (s.debit_minor <> p.debit_sum OR s.credit_minor <> p.credit_sum)));

    -- b02: the only unbalanced journal, debits 100 above credits.
    INSERT INTO seed_check VALUES ('b02', 'bad',
        (SELECT debits - credits = 100 FROM journal WHERE external_ref = 'b02')
        AND (SELECT count(*) FROM journal WHERE debits <> credits) = 1);

    -- b03: one source, exactly two journals with that ref.
    INSERT INTO seed_check VALUES ('b03', 'bad',
        (SELECT count(*) FROM source_document WHERE external_ref = 'b03') = 1
        AND (SELECT count(*) FROM transaction WHERE external_ref = 'b03') = 2);

    -- b04: source 10000, journal 1000000 on the same pair.
    INSERT INTO seed_check VALUES ('b04', 'bad',
        (SELECT s.expected_amount_minor = 10000 AND j.debits = 1000000 AND j.credits = 1000000
                AND j.debit_code = s.debit_account_code AND j.credit_code = s.credit_account_code
           FROM source_document s JOIN journal j USING (external_ref) WHERE external_ref = 'b04'));

    -- b05: source 1000/4000, journal 5000/4000, same amount.
    INSERT INTO seed_check VALUES ('b05', 'bad',
        (SELECT s.debit_account_code = '1000' AND s.credit_account_code = '4000'
                AND j.debit_code = '5000' AND j.credit_code = '4000'
                AND j.debits = s.expected_amount_minor AND j.credits = s.expected_amount_minor
           FROM source_document s JOIN journal j USING (external_ref) WHERE external_ref = 'b05'));

    -- b06: source 1100/4000, journal 4000/1100, same amount.
    INSERT INTO seed_check VALUES ('b06', 'bad',
        (SELECT s.debit_account_code = '1100' AND s.credit_account_code = '4000'
                AND j.debit_code = '4000' AND j.credit_code = '1100'
                AND j.debits = s.expected_amount_minor AND j.credits = s.expected_amount_minor
           FROM source_document s JOIN journal j USING (external_ref) WHERE external_ref = 'b06'));

    -- b07: one journal, two currencies, equal amounts.
    INSERT INTO seed_check VALUES ('b07', 'bad',
        (SELECT currencies = 2 AND debits = credits FROM journal WHERE external_ref = 'b07'));

    -- b08: source 10000, journal 9999 on 1100/4000, nothing on suspense.
    INSERT INTO seed_check VALUES ('b08', 'bad',
        (SELECT s.expected_amount_minor = 10000 AND j.debits = 9999 AND j.credits = 9999
                AND j.debit_code = '1100' AND j.credit_code = '4000' AND NOT j.touches_suspense
           FROM source_document s JOIN journal j USING (external_ref) WHERE external_ref = 'b08'));

    -- b09: suspense nets 2500 on the debit side, no source document.
    INSERT INTO seed_check VALUES ('b09', 'bad',
        (SELECT debit_minor - credit_minor = 2500 FROM stored WHERE code = '9999')
        AND NOT EXISTS (SELECT 1 FROM source_document WHERE external_ref = 'b09'));

    -- b10: a source with no journal.
    INSERT INTO seed_check VALUES ('b10', 'bad',
        EXISTS (SELECT 1 FROM source_document WHERE external_ref = 'b10')
        AND NOT EXISTS (SELECT 1 FROM transaction WHERE external_ref = 'b10'));

    -- c01-c03: one balanced single-currency journal that matches its source exactly.
    INSERT INTO seed_check
    SELECT ref, 'good',
           COALESCE((SELECT count(*) = 1
                            AND bool_and(j.currencies = 1 AND j.debits = j.credits
                                         AND j.debit_code = j.debit_code_max
                                         AND j.credit_code = j.credit_code_max
                                         AND j.debit_code = s.debit_account_code
                                         AND j.credit_code = s.credit_account_code
                                         AND j.debits = s.expected_amount_minor)
                       FROM source_document s JOIN journal j USING (external_ref)
                      WHERE external_ref = ref), false)
    FROM unnest(ARRAY['c01', 'c02', 'c03']) AS ref;

    UPDATE seed_check SET ok = false WHERE ok IS NULL;

    SELECT string_agg(case_id, ', ' ORDER BY case_id) INTO failed FROM seed_check WHERE NOT ok;
    IF failed IS NOT NULL THEN
        RAISE EXCEPTION 'seed check failed for: %', failed;
    END IF;

    IF (SELECT count(*) FROM finding) <> 0
       OR (SELECT count(*) FROM outbox) <> 0
       OR (SELECT count(*) FROM source_document) <> 9
       OR (SELECT count(*) FROM transaction) <> 13
       OR (SELECT count(*) FROM posting) <> 26 THEN
        RAISE EXCEPTION 'seed counts off: finding=% outbox=% source_document=% transaction=% posting=%',
            (SELECT count(*) FROM finding), (SELECT count(*) FROM outbox),
            (SELECT count(*) FROM source_document), (SELECT count(*) FROM transaction),
            (SELECT count(*) FROM posting);
    END IF;
END
$$;

SELECT format('bad=%s good=%s',
              count(*) FILTER (WHERE kind = 'bad' AND ok),
              count(*) FILTER (WHERE kind = 'good' AND ok))
FROM seed_check;
