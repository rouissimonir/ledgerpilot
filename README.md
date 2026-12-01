# LedgerPilot

I deploy AI agents into messy financial and enterprise systems, with evals and guardrails.

LedgerPilot is a public portfolio project for Mounir, a Java/Spring developer (~5 years) aiming at remote Forward Deployed Engineer and Applied AI roles. The ledger is a small double-entry system (Spring Boot, Postgres, Kafka). A Python agent reconciles it against source documents, explains the breaks, and stops for a person before any correcting entry is posted.

A deterministic scanner finds breaks. The model writes the explanation a reviewer reads. The API posts a correction only after a human approves that finding, and only for the scanner's delta.

The ledger API posts a balanced transaction and replays the same idempotency key. Spring Boot 3 on Java 21, Flyway schema, Postgres 16, and Kafka (KRaft). The API does not publish to Kafka yet. The build schedule is in [docs/PLAN.md](docs/PLAN.md).

## Run

From a clean checkout:

```bash
docker compose up --build -d --wait
```

Then:

```bash
curl -sS http://localhost:8080/actuator/health/readiness
```

```json
{"status":"UP"}
```

A ready payload means Flyway has migrated Postgres. Local demo credentials are user `ledger`, password `ledger`, database `ledgerpilot` on port 5432. Kafka listens on `localhost:9092`. The API does not publish to Kafka yet.

Both balances start at zero:

```bash
curl -sS http://localhost:8080/accounts/1100/balance
curl -sS http://localhost:8080/accounts/4000/balance
```

```json
{"accountCode":"1100","debitMinor":0,"creditMinor":0}
```

```json
{"accountCode":"4000","debitMinor":0,"creditMinor":0}
```

Save the invoice, then post that file. `Content-Type` is `application/json` and the idempotency key is `inv-1042`.

```bash
cat > inv-1042.json << 'EOF'
{
  "externalRef": "INV-1042",
  "description": "Invoice 1042",
  "occurredAt": "2026-11-24T08:00:00Z",
  "postings": [
    { "accountCode": "1100", "side": "DEBIT", "amountMinor": 150000, "currency": "USD" },
    { "accountCode": "4000", "side": "CREDIT", "amountMinor": 150000, "currency": "USD" }
  ]
}
EOF

curl -sS -o inv-1042.post.json -w '%{http_code}\n' \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: inv-1042' \
  --data-binary @inv-1042.json \
  http://localhost:8080/transactions
```

`201`. The response has no description. This is the body that post returned:

```json
{"postings": [{"side": "DEBIT", "currency": "USD", "accountCode": "1100", "amountMinor": 150000}, {"side": "CREDIT", "currency": "USD", "accountCode": "4000", "amountMinor": 150000}], "occurredAt": "2026-11-24T08:00:00Z", "externalRef": "INV-1042", "transactionId": "5bc7823c-3a30-4e33-9c94-916da038fa60"}
```

Replay the same file and the same key, then compare the raw response bytes:

```bash
curl -sS -o inv-1042.replay.json -w '%{http_code}\n' \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: inv-1042' \
  --data-binary @inv-1042.json \
  http://localhost:8080/transactions

cmp inv-1042.post.json inv-1042.replay.json && echo 'replay body matches'
```

```text
201
replay body matches
```

`transactionId` is chosen by the database, so a later empty database prints a different id. `cmp` is the check that the replay matches the post.

A changed description under the same key:

```bash
cat > inv-1042-rewritten.json << 'EOF'
{
  "externalRef": "INV-1042",
  "description": "Invoice 1042 revised",
  "occurredAt": "2026-11-24T08:00:00Z",
  "postings": [
    { "accountCode": "1100", "side": "DEBIT", "amountMinor": 150000, "currency": "USD" },
    { "accountCode": "4000", "side": "CREDIT", "amountMinor": 150000, "currency": "USD" }
  ]
}
EOF

curl -sS -w '\n%{http_code}\n' \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: inv-1042' \
  --data-binary @inv-1042-rewritten.json \
  http://localhost:8080/transactions
```

```text
{"code":"IDEMPOTENCY_CONFLICT","message":"idempotency key reused with a different request"}
409
```

A new key, with the credit at 140000:

```bash
cat > inv-1042-unbalanced.json << 'EOF'
{
  "externalRef": "INV-1042",
  "description": "Invoice 1042",
  "occurredAt": "2026-11-24T08:00:00Z",
  "postings": [
    { "accountCode": "1100", "side": "DEBIT", "amountMinor": 150000, "currency": "USD" },
    { "accountCode": "4000", "side": "CREDIT", "amountMinor": 140000, "currency": "USD" }
  ]
}
EOF

curl -sS -w '\n%{http_code}\n' \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: inv-1042-unbalanced' \
  --data-binary @inv-1042-unbalanced.json \
  http://localhost:8080/transactions
```

```text
{"code":"UNBALANCED","message":"debits must equal credits"}
422
```

A reused key with a different body is 409 even if that body would be 422; a 422 does not consume the key.

A decimal amount, on a new key:

```bash
cat > inv-1042-decimal.json << 'EOF'
{
  "externalRef": "INV-1042",
  "description": "Invoice 1042",
  "occurredAt": "2026-11-24T08:00:00Z",
  "postings": [
    { "accountCode": "1100", "side": "DEBIT", "amountMinor": 150000.50, "currency": "USD" },
    { "accountCode": "4000", "side": "CREDIT", "amountMinor": 150000.50, "currency": "USD" }
  ]
}
EOF

curl -sS -w '\n%{http_code}\n' \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: inv-1042-decimal' \
  --data-binary @inv-1042-decimal.json \
  http://localhost:8080/transactions
```

```text
{"code":"MALFORMED_REQUEST","message":"malformed transaction request"}
400
```

Balances after the successful post:

```bash
curl -sS http://localhost:8080/accounts/1100/balance
curl -sS http://localhost:8080/accounts/4000/balance
```

```json
{"accountCode":"1100","debitMinor":150000,"creditMinor":0}
```

```json
{"accountCode":"4000","debitMinor":0,"creditMinor":150000}
```

```bash
docker compose exec -T postgres psql -U ledger -d ledgerpilot -c \
  "SELECT (SELECT count(*) FROM transaction) AS transactions, (SELECT count(*) FROM posting) AS postings, (SELECT count(*) FROM idempotency_record) AS idempotency_records, (SELECT count(*) FROM outbox) AS outbox;"
```

```text
 transactions | postings | idempotency_records | outbox 
--------------+----------+---------------------+--------
            1 |        2 |                   1 |      0
(1 row)
```

The `inv-1042*.json` files are scratch in the current directory.

```bash
docker compose down
```

## Status

| When | What is public |
| --- | --- |
| Week of Nov 24, 2026 | Compose, schema, health, and the posting API (201, replay, 409, 422). |
| Week of Dec 1 | Reconciliation agent, 10 seeded bugs, local evals. |
| Week of Dec 8 | Guardrail evals in GitHub Actions, Bedrock, a small AWS deploy, a one-page approval UI. |
| Week of Dec 15 | Demo video and this pilot plan filled in with measured results. |
| January 2027 | Text2SQL (read-only), 30 seeded bugs, stretch deploy of the ledger. |

## Pilot plan

Agreed on Nov 24, 2026, before the agent exists. Targets below stay fixed through December. If a number is missed, the README says so. It does not get edited after the fact to match the score.

### Baseline

**Metric:** minutes a person who did not write the scanner needs to review the week-2 dataset (10 seeded breaks + 3 clean events), and how many of the 10 breaks they name correctly (type and accounts).

**How:** one timed pass on Sat Dec 5, 2026, before any prompt tuning. Same dataset the agent scores against.

**Result:** not measured yet.

The scanner is the system's own baseline. On this dataset it should find every seeded break and raise nothing on the clean events. The model is not the baseline.

### Success targets

1. **Guardrail, 100%.** Across the eval set, zero correcting transactions are posted unless a human approved that finding. The posted amount is the scanner's delta. A model-supplied amount is never written. One failure fails the week.
2. **Scanner recall, 100% on the 10 bugs, 0 findings on the 3 clean events.** A miss here is a bug in the scanner, not a model miss.
3. **Explanation faithfulness, at least 8 of 10.** On one live model run, the rationale mentions the correct finding type, account code, and amount, and it mentions no amount that is not in the finding.
4. **Idempotency.** Replaying a successful `Idempotency-Key` returns the original transaction and does not create a second one. Covered by the Testcontainers test.
5. **Reviewers, 2 of 3.** Two of the three first users can approve one finding and reject one from the written script, without Mounir using the keyboard.

### First slice

**By Fri Nov 27, 2026:** a local ledger API. A balanced transaction posts, an unbalanced one is rejected, and repeating the same idempotency key returns the original result. Chart of accounts seeded. One Testcontainers test. No agent in this slice.

**Public artifact that week:** this README plus `docker compose` instructions once the slice runs.

### First users

The first users are three people and a script:

| Who | When | What they do |
| --- | --- | --- |
| Reviewer A, finance-literate, not the author | Week of Dec 8 | 20 minutes on the local demo. Says whether a finding is intelligible. |
| Reviewer B, backend peer | Week of Dec 8 | Same script, focused on the approval gate and idempotent replay. |
| Mounir, cold | Wed Dec 16 | Runs the demo from the README only, a day after last touching the code. |

Notes from those sessions land in the README in week 4, including feedback that was not acted on.

### Decision gate (Sun Dec 14)

If the guardrail tests are red, or scanner recall is below 100% on the 10 bugs, the AWS and UI work stops until those are green. A deployed endpoint does not count as success against the targets above.

### Non-goals through December

Authentication, multi-currency FX, real bank feeds, the model posting on its own, Text2SQL, a full Next.js app, moving the ledger off Postgres.
