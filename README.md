# LedgerPilot

An AI reconciliation agent for a double-entry ledger, with evals and guardrails.

LedgerPilot is a small double-entry ledger (Spring Boot, Postgres, Kafka). A Python agent reconciles it against source documents, explains the breaks, and stops for a person before any correcting entry is posted.

A deterministic scanner finds the breaks. A model seam writes the explanation a reviewer reads (a fixed template today). The API posts a correction only after a human approves that finding, and only for the scanner's delta.

The ledger API posts a balanced transaction and replays the same idempotency key. Spring Boot 3 on Java 21, Flyway schema, Postgres 16, and Kafka (KRaft). Every posted journal also writes an outbox event in the same database transaction, and a poller publishes it to Kafka. The build schedule is in [docs/PLAN.md](docs/PLAN.md).

## Demo

Recording: (link after upload).

Muted walkthrough: [docs/demo-script.md](docs/demo-script.md).

## How it works

Week 1 of the plan is in the repository: a double-entry ledger API that posts a balanced journal, updates stored balances in the same database transaction, and replays a successful request under the same `Idempotency-Key`, plus an outbox that publishes each posted journal to Kafka. Persistence is `JdbcTemplate` and Flyway, not JPA. Week 2 has started: the `source_document` and `finding` tables, a read-only `GET /reconcile/snapshot`, a Python package (`agent/`) with an HTTP client and CLI, the seeded eval dataset (10 bugs, 3 clean controls) with a reset script, the deterministic scanner, and the approval gate: finding and decision endpoints, a server-built correction for each finding type, and a LangGraph graph that stops before `apply` until a person has decided. Week 3 adds a one-finding model explanation behind any configured key, the faithfulness scorer, and guardrail evals in CI. The tree also holds a Bedrock model client, the one-page approval UI (`ui/index.html`), and the SAM stack (`infra/aws/template.yaml`). Still open: the SAM stack has not been deployed, the browser check has not been run, `run` uses template explanations, the live eval has no saved report yet, a rescan still lists `MISSING_ENTRY` after the correction, and the demo recording link is pending upload.

### Architecture

`docker compose` starts three services. Requests are served from Postgres only. Kafka receives events from the outbox poller: the API never calls Kafka inside a request, so a broker outage does not fail a post; the event waits in `outbox` until the broker is back.

```mermaid
flowchart LR
  Client[HTTP client] --> API[ledger-api<br/>Spring Boot 3, Java 21]
  API --> PG[(Postgres 16)]
  API -->|outbox poller<br/>ledger.transactions.posted| Kafka[Kafka 4.4 KRaft]

  Agent[Python agent<br/>LangGraph + scanner] -->|GET /reconcile/snapshot<br/>POST /findings| API
  Reviewer[Human reviewer] -->|POST /findings/id/decisions| API
  Agent -->|after approval<br/>POST /findings/id/correction| API
  API -->|correction journal<br/>key corr-findingId| PG
  API -->|ledger.reconciliation.proposed / decided| Kafka
```

What exists today:

- `POST /transactions` posts a balanced journal, or returns the stored 201 on a matching replay.
- `GET /accounts/{code}/balance` reads the stored `account_balance` row. It does not add up postings. An unknown code returns 404 `NOT_FOUND`.
- `GET /transactions/{id}` returns one stored journal: `transactionId`, `externalRef`, `occurredAt`, `correctsFindingId`, and its postings (debits first, then by account code). It never returns the description. An unknown id is 404 `NOT_FOUND`; an id that is not a UUID is 400 `MALFORMED_REQUEST`.
- `GET /reconcile/snapshot` returns everything the scanner reads in one read-only, `REPEATABLE READ` transaction: every stored `account_balance` row, every journal with its postings, and every source document. See [Reconciliation snapshot](#reconciliation-snapshot).
- `POST /findings` stores a scanner finding as `PROPOSED` and writes a `ledger.reconciliation.proposed` outbox event. `GET /findings/{id}` reads it back without the rationale or the evidence figures, and `GET /findings` lists every finding with the same fields, in the scanner's type order.
- `POST /findings/{id}/decisions` records `APPROVED` or `REJECTED` with the person's name, once; a second decision is 409 `DECISION_CONFLICT`. It writes a `ledger.reconciliation.decided` event and never a journal.
- `POST /findings/{id}/correction` applies an approved finding. The body is ignored. See [Approval gate](#approval-gate).
- `GET /actuator/health/readiness` is up after Flyway has migrated.
- `agent/` is a Python 3.12 package (`ledgerpilot_agent`, managed with `uv`) with an `httpx` `LedgerClient`, the deterministic scanner, a LangGraph graph, and a CLI: `python -m ledgerpilot_agent balance 1100`, `snapshot`, `scan`, `run`, `decide`, and `resume`.

A one-page approval UI (`ui/index.html`, see [Review in the browser](#review-in-the-browser)) runs against the local API. The cloud path for the agent API is written as a SAM stack in [`infra/aws`](infra/aws/README.md) and is not deployed yet. Still planned: a model inside the graph's explanation step.

### Data model

Flyway migration `V1__init.sql` creates six tables, and `V3__source_document_and_finding.sql` adds the two reconciliation tables. `V2__seed_chart.sql` loads the chart of accounts and a zero `account_balance` row for each account. That zero row has to exist: a later `SELECT ... FOR UPDATE` locks those rows, and a missing row would mean the lock did nothing.

Money is an integer count of minor units (`amount_minor` / `amountMinor`, Java `long`, Postgres `bigint`). $1,500.00 is `150000`. The API never uses `double` or `BigDecimal`, and Jackson rejects a float or a string for `amountMinor` (400 `MALFORMED_REQUEST`). Amounts on a posting must be greater than zero. Direction lives in `side` (`DEBIT` or `CREDIT`), not in the sign of the amount. A debit adds to `debit_minor`; a credit adds to `credit_minor`. Both columns are running sums, not a single net.

The API accepts only one currency on a transaction. The seed uses `USD`. The posting row still stores a currency code so a later SQL seed can create a mismatch for the scanner.

#### `account`

The chart of accounts. `code` is the public identifier (unique text). `type` is one of `ASSET`, `LIABILITY`, `EQUITY`, `INCOME`, `EXPENSE`. `normal_side` is `DEBIT` or `CREDIT`: assets and expenses are debit-normal; liabilities, equity, and income are credit-normal.

Seeded accounts:

| Code | Name | Type | Normal side |
| --- | --- | --- | --- |
| 1000 | Cash | ASSET | DEBIT |
| 1100 | Accounts receivable | ASSET | DEBIT |
| 2000 | Accounts payable | LIABILITY | CREDIT |
| 3000 | Owner equity | EQUITY | CREDIT |
| 4000 | Sales revenue | INCOME | CREDIT |
| 5000 | Operating expense | EXPENSE | DEBIT |
| 9999 | Suspense | ASSET | DEBIT |

#### `transaction`

One journal entry. `idempotency_key` is unique and stores the key from a successful post. `external_ref` is indexed and not unique; duplicates are allowed on purpose so a later seed can create a `DUPLICATE_EVENT` bug. `description` is stored, never returned on the API, and never logged. `occurred_at` comes from the request. `created_at` is set by the database. `corrects_finding_id` is set only on correction journals; V3 adds its foreign key to `finding`.

#### `posting`

One line of a journal. `amount_minor` must be `> 0`. `currency` is `char(3)`. Indexes exist on `transaction_id` and `account_id`.

#### `account_balance`

A cached running sum per account (`debit_minor`, `credit_minor`). It is updated in the same database transaction as the postings. It is not the source of truth: the scanner compares this row to `sum(postings)` and raise `BALANCE_DRIFT` when they disagree. `GET /accounts/{code}/balance` reads this row.

#### `idempotency_record`

One row per successful post. `key` is the primary key. `request_hash` is a 64-character SHA-256 hex digest of the canonical request. `response_code` and `response_body` (jsonb) are the stored 201. A replay returns those stored bytes and writes nothing.

#### `source_document`

The other side of the reconciliation: one row per economic event the business believes happened. `external_ref` is unique and is the join key to `transaction.external_ref`. `expected_amount_minor` (> 0), `currency`, `debit_account_code`, `credit_account_code`, and `issued_on` describe the journal that should exist. Nothing in the API writes it; seeds and, later, imports do.

#### `finding`

One break found by the scanner. `type` is one of the ten closed types below and `status` is `PROPOSED`, `APPROVED`, `REJECTED`, `CORRECTED`, or `ACKNOWLEDGED` (both `TEXT` plus `CHECK`, like V1). `account_codes` is a `text[]`, `amount_minor` (> 0) is the repair size, `evidence` is `jsonb` of transaction and source-document ids, `rationale` is the reviewer-facing text, `decision_actor` / `decided_at` record the human decision, and `correction_transaction_id` points at the correcting journal. `finding.correction_transaction_id` and `transaction.corrects_finding_id` reference each other, so the finding row exists first and the journal is linked afterwards.

#### `outbox`

One row per event to publish (`id` is also the `eventId`, `topic`, `aggregate_id`, `payload`, `created_at`, `published_at`). `LedgerService.post` inserts one row for every successful post, inside the same database transaction as the journal, so an event exists if and only if the journal committed. A replay or a 422 writes no row.

`OutboxPublisher` runs every second (`@Scheduled`). It locks up to 100 unpublished rows with `FOR UPDATE SKIP LOCKED`, sends each to Kafka keyed by the transaction id, waits for the broker's acknowledgement, and only then sets `published_at`. Delivery is at-least-once: a crash between the send and the commit sends that event again, so consumers dedupe on `eventId`. A send failure rolls the batch back and the next tick retries it. Set `LEDGERPILOT_OUTBOX_PUBLISHER_ENABLED=false` (or `ledgerpilot.outbox.publisher.enabled=false`) to turn the poller off.

Topic `ledger.transactions.posted`. The envelope carries ids, codes, sides, and minor units, never the description:

```json
{"eventId":"…","type":"ledger.transaction.posted","occurredAt":"2026-11-24T08:00:00Z","aggregateId":"<transactionId>","payload":{"transactionId":"<transactionId>","externalRef":"INV-1042","postings":[{"accountCode":"1100","side":"DEBIT","amountMinor":150000,"currency":"USD"},{"accountCode":"4000","side":"CREDIT","amountMinor":150000,"currency":"USD"}]}}
```

### Posting a transaction

`POST /transactions` requires `Content-Type: application/json` and an `Idempotency-Key` header. A missing header, unreadable JSON, or a decimal or string `amountMinor` is 400 `MALFORMED_REQUEST`. After the request is parsed, `IdempotencyFacade` either returns a stored response, raises 409, or calls `LedgerService.post` inside one `@Transactional` method.

```mermaid
sequenceDiagram
  participant C as Client
  participant F as IdempotencyFacade
  participant L as LedgerService
  participant DB as Postgres

  C->>F: POST /transactions + Idempotency-Key
  F->>F: require 1–255 char key and a complete body
  F->>F: SHA-256 of canonical JSON
  F->>DB: findByKey (new read-only transaction)
  alt key exists, same hash
    F-->>C: stored 201 body, nothing written
  else key exists, different hash
    F-->>C: 409 IDEMPOTENCY_CONFLICT
  else key is new
    F->>L: post (one database transaction)
    L->>DB: load account ids by code
    L->>L: LedgerInvariants.check
    alt validation fails
      L-->>C: 422, transaction rolls back, key is free
    else balanced and valid
      L->>DB: insert transaction and postings
      L->>DB: SELECT account_id ... ORDER BY account_id FOR UPDATE
      L->>DB: add debit/credit deltas
      L->>DB: insert idempotency_record (201 body)
      L->>DB: insert outbox row (ledger.transactions.posted)
      L-->>C: 201
    end
  end
```

Validation runs in this order, each failure a 422 with the code below. The idempotency key is not stored, so the client can fix the body and reuse the key.

| Code | Rule |
| --- | --- |
| `POSTING_COUNT` | A transaction must have 2 to 8 postings. |
| `NON_POSITIVE_AMOUNT` | Every `amountMinor` must be at least 1. |
| `UNKNOWN_ACCOUNT` | Every `accountCode` must exist on the chart. |
| `MIXED_CURRENCY` | Every posting on the transaction must use the same currency. |
| `AMOUNT_OVERFLOW` | Debit or credit totals overflow a 64-bit integer (`Math.addExact`). |
| `UNBALANCED` | The debit total must equal the credit total. |
| `MALFORMED_REQUEST` (400) | Missing or empty key, key longer than 255 characters, missing required fields, or a non-integer `amountMinor`. |

If the checks pass, the same database transaction inserts the `transaction` row and each `posting`, locks the affected `account_balance` rows, applies the deltas, and stores the 201 body on `idempotency_record`. Lines that hit the same account are combined first, so that account is updated once.

The lock is a single query: `SELECT account_id FROM account_balance WHERE account_id IN (...) ORDER BY account_id FOR UPDATE`. The `ORDER BY` is Postgres's UUID order, which is not Java's. Locking in one database-defined order avoids deadlocks between concurrent posts that touch the same accounts in a different request order, without a retry loop.

All of that commits together, or none of it does.

### Idempotency

The header is required. The request hash is SHA-256 (lowercase hex) of a canonical JSON document that covers exactly `description`, `externalRef`, `occurredAt`, and `postings`:

- Object keys are written in sorted order (`description`, `externalRef`, `occurredAt`, `postings`; each posting is `accountCode`, `amountMinor`, `currency`, `side`).
- Postings are sorted by `accountCode`, then `side`, then their original index, so a request that only reorders lines hashes the same.
- `occurredAt` is formatted as an ISO-8601 instant in UTC (`2026-11-24T08:00:00Z`). An offset timestamp that names the same instant hashes the same.
- `externalRef` may be `null`. Description is inside the hash, so a wording change under the same key is a conflict.

Rules:

- Same key and same hash: return the stored status and body. Compare them as raw strings; Postgres `jsonb` may reorder keys, and the body written back is `response_body::text` from that column.
- Same key and a different hash: 409 `IDEMPOTENCY_CONFLICT`. This check runs first, even when the new body would have been a 422. The original transaction, description, and balances stay as they were.
- A 422 stores nothing, so the same key can be reused with a fixed body.
- Only a successful post consumes the key.

The facade itself is not `@Transactional`. `LedgerService.post` is. If two requests with the same new key run at once, one insert wins and the other hits Postgres unique-violation `23505` (on `idempotency_record.key` or `transaction.idempotency_key`). That exception is caught **outside** the posting transaction, after that transaction has rolled back. The facade then reads the winning row in a new read-only transaction (`findByKey` uses `Propagation.REQUIRES_NEW`) and applies the same hash check. Catching the conflict inside the posting transaction would leave that transaction marked rollback-only.

### Privacy and logging

`description` is a required field and is saved on `transaction`. It is not included in the 201 body. The API does not log request bodies or descriptions: there is no request-logging filter, JDBC debug logging is off, and Spring's error responses are configured not to echo the message, path, or exception. Logs and (later) model prompts are allowed to carry ids, account codes, sides, and minor-unit amounts only.

### Tests

From `ledger-api/`:

```bash
mvn -B test
```

Surefire runs both `*Test.java` and `*IT.java`. That command should report 32 tests: `RequestHasherTest` (4), `LedgerInvariantsTest` (7), `LedgerPostingIT` (3), `TransactionLookupIT` (3), `OutboxPublisherIT` (1), `ReconcileSnapshotIT` (2), and `ApprovalGateIT` (12).

GitHub Actions runs the same suite on every pull request and on pushes to `main` (`.github/workflows/ledger-api.yml`: JDK 21, `mvn -B verify`). Testcontainers uses the Docker engine that the `ubuntu-latest` runner already has. `.github/workflows/eval-guardrails.yml` runs on pull requests only, with read-only permissions and no secrets or environment: one job runs `mvn -B test` in `ledger-api/`, a parallel one runs `uv sync --locked` and `uv run pytest` in `agent/`.

- `RequestHasherTest` is a unit test with no Spring context. It pins the SHA-256 digest of the sample INV-1042 invoice, checks that reversed postings produce the same digest, checks that an offset timestamp matching `2026-11-24T08:00:00Z` hashes the same, and pins a different digest when `externalRef` is null.
- `LedgerInvariantsTest` is also a unit test. It accepts one balanced invoice and has one failure case for each 422 code: posting count (one line, and nine lines), a zero amount, an unknown account, mixed USD/EUR, unequal debit and credit, and an `amountMinor` sum that overflows `long`.
- `OutboxPublisherIT` is the only test that starts Kafka (Testcontainers `apache/kafka:4.4.0`, next to Postgres) and turns the poller on. It posts a journal, replays it, waits for the single outbox row to get `published_at`, then consumes `ledger.transactions.posted` and asserts exactly one record keyed by the transaction id, with the same `eventId` and no description. The other integration tests set `ledgerpilot.outbox.publisher.enabled=false` and assert the unpublished row in Postgres.
- `ReconcileSnapshotIT` checks the empty ledger (7 chart balances, no journals, no sources), then posts one journal, inserts its source document, and bumps the 1100 cache by 500: the snapshot shows the bumped cache (25500, not 25000), the journal with its two postings, and the source document, and no key outside the allowlist.
- `TransactionLookupIT` posts INV-1042 with the credit line first, then reads it back with `GET /transactions/{id}`: same id, ref, and timestamp, debit line first, no description anywhere in the body. It also pins the 404 for an unknown id and the 400 for an id that is not a UUID.
- `ApprovalGateIT` boots the API on Postgres only. It proposes, decides, and corrects through HTTP: an approved `MISSING_ENTRY` posts one journal for the finding's amount on the finding's accounts under key `corr-{findingId}`, even though the client sent `amountMinor: 1` and its own `Idempotency-Key`; a reject writes nothing, correction is then 409 `FINDING_NOT_APPROVED`, and a second decision is 409 `DECISION_CONFLICT`; a `PROPOSED` finding cannot be corrected; a second correction posts nothing; `BALANCE_DRIFT` recomputes the stored row with no journal; `CURRENCY_MISMATCH` becomes `ACKNOWLEDGED`; `UNBALANCED_JOURNAL` gets its missing line on the original journal, and a wrong amount is 409 `REPAIR_AMOUNT`; `appendPosting` refuses every other type; evidence with free text is 400; a client cannot post under a `corr-` key; an unknown finding is 404.
- `LedgerPostingIT` boots the API on a random port against a Testcontainers `postgres:16` container, using `@ServiceConnection` so the test does not use the `localhost:5432` URL in `application.yml`. The test class is not `@Transactional`. It covers: a balanced INV-1042 post returns 201 with no description in the body, writes 1 transaction, 2 postings, 1 idempotency row and 1 unpublished outbox row whose envelope names the transaction and has no description, and moves 1100 to debit 150000 and 4000 to credit 150000; a replay returns the identical body string and leaves those counts unchanged; an unbalanced post (credit 140000) returns 422 `UNBALANCED`, writes nothing, and leaves the key free for a later balanced post; the same key with a changed description returns 409 and does not change the stored description or the balances.

`GET /accounts/{code}/balance` is exercised by the integration test. A Docker Desktop (or Engine) install is needed for Testcontainers. Compose is not required for `mvn test`.

From `agent/` (Python 3.12, [uv](https://docs.astral.sh/uv/)):

```bash
uv sync
uv run pytest
```

That reports 58 tests. `tests/test_tools.py` drives `LedgerClient` and the CLI through `httpx.MockTransport`, so no API has to run. `tests/test_scan.py` runs the scanner on `evals/fixtures/snapshot-v1.json`: one finding per closed type with the accounts and amount from `cases.yaml`, nothing citing c01–c03, closed type order, both figures on the amount and rounding findings, no pair finding on the b03 duplicates or a journal 1 unit over its source, the whole-account drift sum, determinism under reordering, no mutation of the input, and a `ValueError` for non-integer amounts or an unknown side. `tests/test_apply_gate.py` runs the graph against a fake API with an in-memory checkpointer: a run stops before `apply` with ten proposals and no correction; resuming without an approval corrects nothing; writing `decision: APPROVED` and `amountMinor: 1` into graph state corrects nothing; only the finding the API reports as `APPROVED` is corrected, with an empty `{}` body; re-running `apply` does not correct twice; the CLI `run` / `decide` / `resume` path works through a SQLite checkpoint. `tests/test_explain.py` never touches the network: it fakes each provider with `httpx.MockTransport` and passes explicit environment mappings, and checks that no key means no model, the first key wins, `repr` hides the key, the prompt carries only the finding's fields, a 200 is parsed, a 500, a connection error, or a blank answer falls back to the template, and the `explain` command reports `model` or `template` as its source. `tests/test_faithfulness.py` scores the frozen rationales: both good rows pass (the b01 one is the template), both bad rows fail on their invented amount, `5000` does not count as `500`, and `10000` does not count as `1000`. `tests/test_guardrails.py` checks that a model answer with an invented amount is stored as the template (and the raw text scores as a miss), even past the 2000-character cap, that a faithful answer is stored as written, and that `redact()` (`agent/src/ledgerpilot_agent/redact.py`) drops `description`, `memo`, `rationale`, and `prompt` at every level while keeping amounts, account codes, currency, and ids. The `agent` and `eval-guardrails` workflows in GitHub Actions run the same two commands.

### Reconciliation snapshot

`GET /reconcile/snapshot` is the only read the scanner needs. It has exactly three keys:

```json
{
  "balances": [{"accountCode": "1100", "debitMinor": 150000, "creditMinor": 0}],
  "transactions": [{
    "transactionId": "…", "externalRef": "INV-1042", "occurredAt": "2026-11-24T08:00:00Z",
    "postings": [{"accountCode": "1100", "side": "DEBIT", "amountMinor": 150000, "currency": "USD"}]
  }],
  "sourceDocuments": [{
    "id": "…", "externalRef": "INV-1042", "expectedAmountMinor": 150000, "currency": "USD",
    "debitAccountCode": "1100", "creditAccountCode": "4000", "issuedOn": "2026-11-24"
  }]
}
```

`balances` is the stored cache, ordered by account code, not a recomputed sum: the drift check needs the cache as stored. `transactions` are ordered by `occurredAt` then id, and postings inside each are debits first, then by account code. `sourceDocuments` are ordered by `externalRef`. No description, account name, idempotency key, or finding text is selected, and `ReconcileSnapshotIT` fails if any key outside that list appears.

### Seeded cases

The eval dataset is 10 seeded bugs and 3 clean controls, one SQL file each in `ledger-api/src/main/resources/db/seed/`. They are outside `db/migration`, so Flyway never loads them and the integration tests never see them. `scripts/reset-ledger.sh` drops the Compose volumes, boots the stack, lets Flyway apply V1–V3, feeds every seed file to `psql` with `ON_ERROR_STOP`, and runs `scripts/check-seeds.sql`. Two of the bugs (b02, b07) are journals the API would reject with 422, which is why the seeds are SQL and not API posts.

| Case | Type | What the seed does | Accounts | Repair (minor units) |
| --- | --- | --- | --- | --- |
| b01 | `BALANCE_DRIFT` | Balanced 20000 journal on 1100/4000, then the 1100 debit cache is bumped by 500 | 1100 | 500 |
| b02 | `UNBALANCED_JOURNAL` | Debit 1000 for 1000, credit 2000 for 900 | 1000, 2000 | 100 |
| b03 | `DUPLICATE_EVENT` | One 30000 source, two journals with the same `external_ref` under two keys | 1100, 4000 | 30000 |
| b04 | `AMOUNT_MISMATCH` | Source 10000, journal 1000000 (scale error) | 1100, 4000 | 990000 |
| b05 | `WRONG_ACCOUNT` | Source debit 1000 / credit 4000, journal debited 5000 | 1000, 5000 | 45000 |
| b06 | `SWAPPED_SIDES` | Source 1100/4000 for 80000, journal is the exact reverse | 1100, 4000 | 160000 |
| b07 | `CURRENCY_MISMATCH` | Debit 5000 75000 USD, credit 2000 75000 EUR | 5000, 2000 | 75000 |
| b08 | `ROUNDING_GAP` | Source 10000, journal 9999 on 1100/4000 | 1100, 4000 | 1 |
| b09 | `SUSPENSE_BALANCE` | 2500 parked on suspense 9999 against 3000, no source | 9999 | 2500 |
| b10 | `MISSING_ENTRY` | Source 12000 debit 2000 / credit 1000, no journal | 2000, 1000 | 12000 |
| c01–c03 | clean | One source and the one matching journal each (150000, 6400, 8800) | — | — |

Every file uses fixed ids (`10000000-…` for journals, `20000000-…` for sources), stores the case id as the description, and adds each posting to `account_balance` with `+=`, so the only cache lie is b01's 500. The same table, as data, is `agent/evals/dataset/v1/cases.yaml` (`id`, `seed`, `expected_type`, `expected_accounts`, `expected_amount_minor`).

`check-seeds.sql` is a `DO` block with one predicate per case (for example, b01: only 1100's stored debit differs from its posting sum, by exactly 500; c01: exactly one balanced single-currency journal whose accounts and amount equal the source). It also requires 13 journals, 26 postings, 9 source documents, and 0 findings and outbox rows. Any failure raises an exception that names the case ids. On success it prints `bad=10 good=3`, and the reset script fails unless `cases.yaml` has the same 10 and 3.

`agent/evals/fixtures/snapshot-v1.json` is `GET /reconcile/snapshot` captured right after a reset (`scripts/export-snapshot.sh`). The scanner tests run on that file with no database, so the fixture and the seeds cannot drift apart without a visible diff.

### Reconciliation agent

The HTTP client, the CLI, the scanner (`scan.py`), and the graph (`graph.py`) exist today. The explanation step uses a fixed template in the graph; `model.py` can also call one hosted model over plain HTTP when a key is set.

The agent is a Python 3.12 package (`ledgerpilot_agent`) driven by LangGraph:

```text
load_snapshot → scan → explain → propose → (human approval interrupt) → apply → summarize
```

```mermaid
flowchart LR
  load_snapshot --> scan --> explain --> propose --> interrupt["interrupt before apply"]
  interrupt --> apply --> summarize
```

`run` compiles that graph with `interrupt_before=["apply"]` and explains with the template `"{type} on {codes} for {amountMinor} {currency}"`.

`load_snapshot` calls `GET /reconcile/snapshot` through `LedgerClient.get_snapshot()`. The snapshot plus a new `run_id` is the state the scanner sees.

`scan` (`agent/src/ledgerpilot_agent/scan.py`) is ten pure functions, one per finding type, standard library only. It does no I/O, never calls the model, never mutates the snapshot, and returns findings sorted by type order, so the same snapshot always gives the same list. The ten types, one seeded bug each:

| Type | What it detects |
| --- | --- |
| `BALANCE_DRIFT` | Stored debit/credit on `account_balance` does not equal the sum of postings for that account. |
| `UNBALANCED_JOURNAL` | One transaction's debits do not equal its credits. |
| `DUPLICATE_EVENT` | More than one transaction shares a source document's `external_ref`. |
| `AMOUNT_MISMATCH` | The linked ledger amount differs from the source document by more than 1 minor unit. |
| `WRONG_ACCOUNT` | Linked accounts differ from the source pair, and the pair is not simply reversed. |
| `SWAPPED_SIDES` | Debit and credit codes are the source pair reversed. |
| `CURRENCY_MISMATCH` | A transaction's postings use more than one currency. |
| `ROUNDING_GAP` | Source amount minus the linked total is exactly 1 minor unit. |
| `SUSPENSE_BALANCE` | Account 9999 has a non-zero net. |
| `MISSING_ENTRY` | A source document has no transaction. |

How the checks decide:

- Journals join source documents by `externalRef`. A journal with no ref joins nothing.
- `BALANCE_DRIFT` compares each stored row with the sum of every posting on that account, across all journals. The amount is `|stored debit − sum| + |stored credit − sum|`.
- The four source-pair checks (`AMOUNT_MISMATCH`, `WRONG_ACCOUNT`, `SWAPPED_SIDES`, `ROUNDING_GAP`) run only when a source has exactly one journal, that journal is balanced, and it uses one currency. Otherwise the duplicate, unbalanced, or currency check already owns that break, and a pair check on top would report it twice. A journal 1 unit *above* its source raises nothing.
- `SWAPPED_SIDES` is the exact reverse of the source pair; its repair is twice the event amount. Any other account difference is `WRONG_ACCOUNT`.
- `SUSPENSE_BALANCE` is the posting net on 9999, even when the stored row is correct. The offset account (3000) is fixed in the correction, not on the finding.
- A finding carries `type`, `accountCodes`, `amountMinor` (the positive repair size), `currency`, and `evidence` (transaction ids, source-document ids, and for `AMOUNT_MISMATCH` / `ROUNDING_GAP` the expected and actual figures). Account codes are in repair order, debit first. No free text.

On the seeded snapshot the scanner returns exactly the ten expected findings and nothing that cites c01–c03:

```bash
cd agent
uv run python -m ledgerpilot_agent scan --file evals/fixtures/snapshot-v1.json
```

Without `--file` it scans the live `GET /reconcile/snapshot`.

`explain` asks a model for one line of rationale per finding and nothing else. It cannot add findings or supply an amount that gets posted. If there is no model, the call fails, or it returns nothing, the template `"{type} on {codes} for {amountMinor} {currency}"` is stored instead, so a model outage cannot hide a real break. Today `run` and `resume` use the template. `explain --type X` sends one finding to a hosted model when a key is set (see [agent/README.md](agent/README.md)); the prompt holds only the type, account codes, amount, currency, and evidence ids. A model answer that cites any number of three or more digits other than the finding's amount and account codes is dropped and the template is stored instead; the whole answer is checked before it is cut to 2000 characters.

`propose` posts each finding to `POST /findings` as `PROPOSED`. The graph is compiled with `interrupt_before=["apply"]`, so every run stops there with nothing posted. A person approves or rejects each finding through the API. On resume, `apply` asks `GET /findings/{id}` for each status and acts only on `APPROVED`; a `decision` or `amountMinor` written into graph state is never read. For each approved finding it calls `POST /findings/{id}/correction` with an empty body. The server, not the agent, builds the repair from the stored finding.

### Approval gate

The correction endpoint reads nothing from the request. `CorrectionFacade` (not transactional, like `IdempotencyFacade`) calls `CorrectionService.applyApproved`, which locks the finding row `FOR UPDATE`, refuses anything that is not `APPROVED` with 409 `FINDING_NOT_APPROVED`, re-checks the finding against the books, and writes the repair, the finding's new status, and its outbox event in one transaction. A journal repair goes through the same `LedgerService` path as `POST /transactions`, under idempotency key and description `corr-{findingId}`, dated at the decision, with `corrects_finding_id` set, and returns 201 with the stored body. If two applies race, the loser hits the `corr-{findingId}` unique key, rolls back, and gets the winner's stored response. A client cannot post `POST /transactions` under a `corr-` key (400).

| Type | Repair | Status |
| --- | --- | --- |
| `MISSING_ENTRY` | New journal: debit `accountCodes[0]`, credit `accountCodes[1]`, the finding amount. | 201, `CORRECTED` |
| `DUPLICATE_EVENT` | Reverse the later of the duplicate journals line by line; its debits must equal the finding amount. | 201, `CORRECTED` |
| `AMOUNT_MISMATCH` | The gap between the journal and its source must equal the finding amount. Overstated: credit it back; understated: post the rest in source direction. | 201, `CORRECTED` |
| `WRONG_ACCOUNT` | Reclass the amount: debit the source account, credit the one used. More than one wrong account is 422 `REPAIR_NOT_READY`. | 201, `CORRECTED` |
| `SWAPPED_SIDES` | Source direction for the finding amount (already twice the event). | 201, `CORRECTED` |
| `ROUNDING_GAP` | Source direction for 1 minor unit. | 201, `CORRECTED` |
| `SUSPENSE_BALANCE` | Clear 9999 against 3000 on whichever side 9999 nets to; the net must equal the finding amount. | 201, `CORRECTED` |
| `BALANCE_DRIFT` | Recompute the stored `account_balance` row from postings. No journal. | 200, `CORRECTED` |
| `UNBALANCED_JOURNAL` | Append the missing line to the original journal (`LedgerRepository.appendPosting`, which refuses every other type). The gap must equal the finding amount. | 200, `CORRECTED` |
| `CURRENCY_MISMATCH` | Nothing posted. | 200, `ACKNOWLEDGED` |

A figure that no longer matches the books is 409 `REPAIR_AMOUNT` and nothing is written; the finding stays `APPROVED`.

Most repairs are a new journal that leaves history in place. Two exceptions are named by the scanner: `BALANCE_DRIFT` recomputes the balance row from postings (a new journal would change the books to match a bad cache); `UNBALANCED_JOURNAL` appends the missing posting on the original journal. `CURRENCY_MISMATCH` posts nothing and becomes `ACKNOWLEDGED` (inventing an FX rate is out of scope). A reject writes nothing. A second apply posts nothing: the status is already `CORRECTED` or `ACKNOWLEDGED`, so it is 409 `FINDING_NOT_APPROVED`.

Evals use the 10 seeded bugs (b01–b10) and 3 clean events (c01–c03) above. Scanner tests (`agent/tests/test_scan.py`, no model, no database) run on the committed snapshot fixture and check each finding's type, accounts, and amount against `cases.yaml`: today they find all 10 and raise nothing on the clean events. `ApprovalGateIT` and `test_apply_gate.py` already check that nothing is corrected without an approval and that the client cannot set the amount. The faithfulness scorer (`agent/src/ledgerpilot_agent/score.py`, re-exported from `agent/evals/score.py`) checks that a rationale names the finding type, every account code, and the repair amount as whole numbers, and that no other number of three or more digits remains. `agent/evals/fixtures/hypotheses.json` freezes one good and one bad rationale for b01 and for b10. The `eval-guardrails` workflow (GitHub Actions, no cloud credentials) runs these on every pull request: a correction is posted only after approval, and only for the scanner's delta; a rationale with an invented amount is never stored; free-text keys are redacted. A live Bedrock run will be dispatch-only and not a merge gate. There is no LLM-as-judge.

Week 3 will deploy the **agent API**, not the ledger. The ledger stays on Compose. The planned AWS cut is a SAM stack: a Python Lambda, an HTTP API, DynamoDB tables for findings and runs, Amazon Bedrock plus a Guardrail (PII filters and a denied topic for posting without approval), and IAM scoped to those resource ARNs (`InvokeModel` / `Converse`, `ApplyGuardrail`, DynamoDB item operations, and that function's log group). No `*` resource, no VPC, no RDS in December. The recorded demo uses the local path, where an approval posts a real correcting journal. The cloud path explains findings and records approvals; it does not write to Postgres.

### Repository layout

```text
ledgerpilot/
├── README.md
├── .github/workflows/
│   ├── agent.yml               # uv sync + pytest on pull requests and main
│   ├── eval-guardrails.yml     # mvn -B test + pytest on pull requests, no secrets
│   ├── eval-live.yml           # manual only: live model report, uploads last-report
│   └── ledger-api.yml          # mvn -B verify on pull requests and main
├── agent/                      # Python 3.12, uv
│   ├── pyproject.toml
│   ├── uv.lock
│   ├── evals/
│   │   ├── dataset/v1/cases.yaml   # expected finding per seeded case
│   │   ├── fixtures/hypotheses.json   # frozen good and bad rationales
│   │   ├── fixtures/snapshot-v1.json  # snapshot of the seeded ledger
│   │   └── score.py            # re-exports the faithfulness scorer
│   ├── src/ledgerpilot_agent/
│   │   ├── cli.py              # balance|snapshot|scan|explain|live|run|decide|resume
│   │   ├── explain.py          # rationale with template fallback
│   │   ├── graph.py            # LangGraph, interrupt before apply
│   │   ├── model.py            # model seam, StubModel, HTTP model from env keys
│   │   ├── redact.py           # drops description, memo, rationale, prompt
│   │   ├── report.py           # live model report over the seeded snapshot
│   │   ├── scan.py             # the ten deterministic checks
│   │   ├── score.py            # faithfulness scorer
│   │   └── tools.py            # LedgerClient (httpx)
│   └── tests/
├── docker-compose.yml          # Postgres 16, Kafka 4.4 KRaft, ledger-api
├── scripts/
│   ├── reset-ledger.sh         # wipe volumes, boot, load seeds, check bad=10 good=3
│   ├── check-seeds.sql
│   └── export-snapshot.sh      # refresh agent/evals/fixtures/snapshot-v1.json
├── docs/
│   ├── PLAN.md                 # build plan and day-by-day checklist
│   └── pull-requests.md        # what each stacked pull request added
└── ledger-api/                 # Maven, Java 21, Spring Boot 3.5
    ├── Dockerfile
    ├── pom.xml
    └── src/
        ├── main/java/dev/mounir/ledgerpilot/
        │   ├── LedgerApplication.java
        │   ├── account/        # account lookup and stored balance
        │   ├── api/            # controllers, error body, Jackson config
        │   ├── finding/        # findings, decisions, corrections
        │   ├── idempotency/    # facade, hasher, stored response
        │   ├── ledger/         # command, invariants, posting service, journal lookup
        │   ├── outbox/         # outbox rows, Kafka poller, event envelope
        │   └── reconcile/      # read-only snapshot for the scanner
        ├── main/resources/
        │   ├── application.yml
        │   └── db/migration/
        │       ├── V1__init.sql
        │       ├── V2__seed_chart.sql
        │       └── V3__source_document_and_finding.sql
        ├── main/resources/db/seed/   # b01–b10, c01–c03; loaded by the reset script only
        └── test/java/dev/mounir/ledgerpilot/
            ├── finding/ApprovalGateIT.java
            ├── idempotency/RequestHasherTest.java
            ├── ledger/
            │   ├── LedgerInvariantsTest.java
            │   ├── LedgerPostingIT.java
            │   └── TransactionLookupIT.java
            ├── outbox/OutboxPublisherIT.java
            └── reconcile/ReconcileSnapshotIT.java
```

Also in the tree: a model client and faithfulness evals inside `agent/`, `ui/index.html`, and `infra/aws/template.yaml`. The SAM stack has not been deployed, the browser check has not been run, `run` uses template explanations, the live eval has no saved report yet, a rescan still lists `MISSING_ENTRY` after the correction, and the demo recording link is pending upload.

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

A ready payload means Flyway has migrated Postgres. Local demo credentials are user `ledger`, password `ledger`, database `ledgerpilot` on port 5432. Kafka listens on `localhost:9092`; the API reaches it as `kafka:19092` inside Compose.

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

Read the journal back by id (the id is in `inv-1042.post.json`):

```bash
TX_ID=$(python3 -c 'import json; print(json.load(open("inv-1042.post.json"))["transactionId"])')
curl -sS http://localhost:8080/transactions/$TX_ID
```

```json
{"transactionId":"5bc7823c-3a30-4e33-9c94-916da038fa60","externalRef":"INV-1042","occurredAt":"2026-11-24T08:00:00Z","correctsFindingId":null,"postings":[{"accountCode":"1100","side":"DEBIT","amountMinor":150000,"currency":"USD"},{"accountCode":"4000","side":"CREDIT","amountMinor":150000,"currency":"USD"}]}
```

The description is not in that body either.

```bash
docker compose exec -T postgres psql -U ledger -d ledgerpilot -c \
  "SELECT (SELECT count(*) FROM transaction) AS transactions, (SELECT count(*) FROM posting) AS postings, (SELECT count(*) FROM idempotency_record) AS idempotency_records, (SELECT count(*) FROM outbox) AS outbox, (SELECT count(*) FROM outbox WHERE published_at IS NOT NULL) AS published;"
```

```text
 transactions | postings | idempotency_records | outbox | published 
--------------+----------+---------------------+--------+-----------
            1 |        2 |                   1 |      1 |         1
(1 row)
```

One outbox row for the one journal; the replay, the 409, the 422, and the 400 wrote none. `published` turns 1 within about a second of the post. Read the event from Kafka:

```bash
docker compose exec -T kafka /opt/kafka/bin/kafka-console-consumer.sh \
  --bootstrap-server localhost:9092 --topic ledger.transactions.posted \
  --from-beginning --formatter-property print.key=true --timeout-ms 8000
```

The key is the transaction id, and the value is the envelope above (Postgres `jsonb` may print its keys in another order). The consumer stops after 8 seconds of silence and prints a `TimeoutException` and `Processed a total of 1 messages`; that is expected.

The reconciliation snapshot now holds that one journal, the seven balance rows, and no source documents:

```bash
curl -sS http://localhost:8080/reconcile/snapshot
```

```json
{"balances":[{"accountCode":"1000","debitMinor":0,"creditMinor":0},{"accountCode":"1100","debitMinor":150000,"creditMinor":0},{"accountCode":"2000","debitMinor":0,"creditMinor":0},{"accountCode":"3000","debitMinor":0,"creditMinor":0},{"accountCode":"4000","debitMinor":0,"creditMinor":150000},{"accountCode":"5000","debitMinor":0,"creditMinor":0},{"accountCode":"9999","debitMinor":0,"creditMinor":0}],"transactions":[{"transactionId":"5bc7823c-3a30-4e33-9c94-916da038fa60","externalRef":"INV-1042","occurredAt":"2026-11-24T08:00:00Z","postings":[{"accountCode":"1100","side":"DEBIT","amountMinor":150000,"currency":"USD"},{"accountCode":"4000","side":"CREDIT","amountMinor":150000,"currency":"USD"}]}],"sourceDocuments":[]}
```

The same reads from the Python client:

```bash
cd agent
uv run python -m ledgerpilot_agent balance 1100
uv run python -m ledgerpilot_agent snapshot
cd ..
```

```text
{"accountCode": "1100", "debitMinor": 150000, "creditMinor": 0}
{"balances": 7, "transactions": 1, "sourceDocuments": 0}
```

An unknown code prints `ledger API error: 404 NOT_FOUND: unknown account` and exits 1.

The `inv-1042*.json` files are scratch in the current directory.

### Reset to the seeded cases

This wipes the database (including the INV-1042 post above) and loads b01–b10 and c01–c03:

```bash
bash scripts/reset-ledger.sh
```

The last line is:

```text
bad=10 good=3
```

The seeded ledger, from the Python client:

```bash
cd agent
uv run python -m ledgerpilot_agent balance 1100
uv run python -m ledgerpilot_agent snapshot
cd ..
```

```text
{"accountCode": "1100", "debitMinor": 1240499, "creditMinor": 80000}
{"balances": 7, "transactions": 13, "sourceDocuments": 9}
```

1100's stored debit is 1240499: the 1239999 its postings add up to, plus b01's 500.

### Review and correct

One clean run on the freshly reset ledger: reject one finding, approve one, and look at the journal the approval creates. Finding and transaction ids change on every reset; the ones below are from one run.

Before the run, the seeded ledger has 13 transactions and 26 postings:

```bash
docker compose exec -T postgres psql -U ledger -d ledgerpilot -tA -c \
  "SELECT (SELECT count(*) FROM transaction), (SELECT count(*) FROM posting);"
```

```text
13|26
```

Run the graph from `agent/`. It scans, proposes the ten findings, and stops before `apply`:

```bash
cd agent
rm -f ledgerpilot-runs.sqlite
uv run python -m ledgerpilot_agent run --thread demo > /tmp/run.jsonl
cat /tmp/run.jsonl
```

`/tmp/run.jsonl` holds one line per finding (ten in all); the last line below is what `run` prints on stderr:

```text
{"findingId": "6aa0dfc4-3304-44b4-92a1-e7bd7b0abfdd", "type": "BALANCE_DRIFT", "accountCodes": ["1100"], "amountMinor": 500, "currency": "USD"}
{"findingId": "e24c932e-a4cd-47e2-8567-fb2018c89794", "type": "UNBALANCED_JOURNAL", "accountCodes": ["1000", "2000"], "amountMinor": 100, "currency": "USD"}
{"findingId": "f5ddf1b7-2390-4e3a-ab06-1f1755e37120", "type": "DUPLICATE_EVENT", "accountCodes": ["1100", "4000"], "amountMinor": 30000, "currency": "USD"}
...
{"findingId": "9b79a4b4-a88d-4f47-bb0c-0db46a576d1c", "type": "MISSING_ENTRY", "accountCodes": ["2000", "1000"], "amountMinor": 12000, "currency": "USD"}
stopped before apply; record decisions, then resume --thread demo
```

Nothing is posted yet: the counts are still `13|26`. Reject the duplicate and approve the missing entry, each as a named person, then resume the same thread from the same folder:

```bash
DUP=$(jq -r 'select(.type=="DUPLICATE_EVENT") | .findingId' /tmp/run.jsonl)
MISSING=$(jq -r 'select(.type=="MISSING_ENTRY") | .findingId' /tmp/run.jsonl)
uv run python -m ledgerpilot_agent decide "$DUP" REJECTED --actor monir
uv run python -m ledgerpilot_agent decide "$MISSING" APPROVED --actor monir
uv run python -m ledgerpilot_agent resume --thread demo
```

```text
{"findingId": "f5ddf1b7-2390-4e3a-ab06-1f1755e37120", "status": "REJECTED", "actor": "monir"}
{"findingId": "9b79a4b4-a88d-4f47-bb0c-0db46a576d1c", "status": "APPROVED", "actor": "monir"}
{"findingId": "6aa0dfc4-3304-44b4-92a1-e7bd7b0abfdd", "outcome": "PROPOSED"}
...
{"findingId": "f5ddf1b7-2390-4e3a-ab06-1f1755e37120", "outcome": "REJECTED"}
...
{"findingId": "9b79a4b4-a88d-4f47-bb0c-0db46a576d1c", "outcome": "CORRECTED"}
{"proposed": 10, "PROPOSED": 8, "REJECTED": 1, "CORRECTED": 1}
```

The eight undecided findings stay `PROPOSED` and are left alone. The checkpoint is `agent/ledgerpilot-runs.sqlite` (ignored by git); `--db` moves it.

The two findings as the API stores them:

```bash
curl -s localhost:8080/findings/$DUP
curl -s localhost:8080/findings/$MISSING
```

```json
{"findingId":"f5ddf1b7-2390-4e3a-ab06-1f1755e37120","runId":"449ec9f8-dbd3-4347-a6a6-3bb108d485c4","type":"DUPLICATE_EVENT","status":"REJECTED","accountCodes":["1100","4000"],"amountMinor":30000,"currency":"USD","actor":"monir","decidedAt":"2026-12-08T17:12:05.985Z","correctionTransactionId":null}
{"findingId":"9b79a4b4-a88d-4f47-bb0c-0db46a576d1c","runId":"449ec9f8-dbd3-4347-a6a6-3bb108d485c4","type":"MISSING_ENTRY","status":"CORRECTED","accountCodes":["2000","1000"],"amountMinor":12000,"currency":"USD","actor":"monir","decidedAt":"2026-12-08T17:12:06.102Z","correctionTransactionId":"665d8ab8-c6b2-4fc9-b188-ba9499e27b97"}
```

The rejected finding has no correction. The approved one points at the journal the server built from the stored finding:

```bash
curl -s localhost:8080/transactions/$(curl -s localhost:8080/findings/$MISSING | jq -r .correctionTransactionId)
```

```json
{"transactionId":"665d8ab8-c6b2-4fc9-b188-ba9499e27b97","externalRef":null,"occurredAt":"2026-12-08T17:12:06.102Z","correctsFindingId":"9b79a4b4-a88d-4f47-bb0c-0db46a576d1c","postings":[{"accountCode":"2000","side":"DEBIT","amountMinor":12000,"currency":"USD"},{"accountCode":"1000","side":"CREDIT","amountMinor":12000,"currency":"USD"}]}
```

Debit 12000 on 2000, credit 12000 on 1000, dated at the decision. In Postgres it is one new transaction with two postings, under key `corr-{findingId}`:

```bash
cd ..
docker compose exec -T postgres psql -U ledger -d ledgerpilot -tA -c \
  "SELECT (SELECT count(*) FROM transaction), (SELECT count(*) FROM posting);"
docker compose exec -T postgres psql -U ledger -d ledgerpilot -tA -c \
  "SELECT idempotency_key, corrects_finding_id FROM transaction WHERE corrects_finding_id IS NOT NULL;"
```

```text
14|28
corr-9b79a4b4-a88d-4f47-bb0c-0db46a576d1c|9b79a4b4-a88d-4f47-bb0c-0db46a576d1c
```

Replaying either step posts nothing. A second `resume` on the finished thread:

```text
thread demo is not waiting at apply
```

and exits 1. A second correction call for the same finding (the body is ignored):

```bash
curl -s -X POST -H 'Content-Type: application/json' -d '{}' localhost:8080/findings/$MISSING/correction
```

```text
{"code":"FINDING_NOT_APPROVED","message":"finding is not approved"}
```

with HTTP 409. The counts stay `14|28`.

A fresh `scan` after this still lists 10 findings, `MISSING_ENTRY` included. The correction journal has no `externalRef`, so it is not linked to b10's source document, and the scanner does not yet net correction journals against their source.

```bash
docker compose down
```

### Review in the browser

`ui/index.html` is one static page for the same review against the local API. Serve it on port 8088 (the only origins the API allows, besides `127.0.0.1:8088`); it does not work from `file://`:

```bash
python3 -m http.server 8088 --directory ui
```

Open http://localhost:8088. A banner says it is a demo with no authentication. The page lists `GET /findings` (type, account codes, `amountMinor` as the integer, currency, status, actor, correction transaction) with Approve and Reject on each `PROPOSED` row.

- Approve records `APPROVED` with the reviewer name, then calls `POST /findings/{id}/correction` with `{}`. The server builds the postings and the `corr-{findingId}` key. If the decision returns 409, the page stops and never calls correction.
- Reject only records `REJECTED`.
- A row locks on the first click, before any request, and a decided row has no active buttons. The API's 409s back that up, so a second click never posts a second journal.

A finding the page has already applied should not also be `resume`d: `resume` calls correction, gets 409 `FINDING_NOT_APPROVED`, prints that code, and posts nothing.

The browser check has not been run yet. On a freshly reset ledger after `run`: ten `PROPOSED` rows; Reject on `DUPLICATE_EVENT` keeps `13|26`; Approve on `MISSING_ENTRY` gives `14|28` with one `corr-{id}` key; a second click on either row changes nothing.

### Cloud agent API

The SAM stack in [infra/aws](infra/aws/README.md) puts the agent behind an HTTP API: one Python Lambda, DynamoDB for findings and runs, and a Bedrock guardrail on every explanation. It is not deployed yet. The live Bedrock call from Lambda has not been run.

Cloud approvals do not post to Postgres. The local path does.

#### Deploy

From `infra/aws`:

```bash
sam validate --lint
sam build
sam deploy --profile "$AWS_PROFILE" --region "$AWS_REGION" \
  --parameter-overrides "BudgetEmail=you@example.com"
```

[infra/aws/README.md](infra/aws/README.md) lists the routes and the calls to check after a deploy. The HTTP API has no authentication, so delete the stack when it is not in use. Deploy to the same region as the `AWS_REGION` repository variable, so the live eval and the stack call Bedrock in one region.

#### Cost

The stack creates a budget named `ledgerpilot-monthly` at $10 a month. It sends email alerts at 80% and 100% of the budget to the address given as `BudgetEmail`.

#### Teardown

```bash
sam delete --stack-name ledgerpilot
```

#### Live eval (manual)

`.github/workflows/eval-live.yml` runs only when started by hand. It scans the committed snapshot, asks the configured Bedrock model for one sentence per seeded bug, and scores each sentence for faithfulness and for the amount guardrail. The report holds ids, flags, and counts, never the model's text.

1. Add the repository secrets `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`.
2. Add the repository variables `BEDROCK_MODEL_ID` and `AWS_REGION`.
3. Open Actions, choose eval-live, and select Run workflow.
4. Download the `last-report` artifact from the run.

No result from this workflow is recorded here yet.

## Status

The compose stack, the posting API with its Kafka outbox, the seeded cases, the scanner, and the approval gate with its LangGraph graph are public. A one-finding model explanation, the faithfulness scorer, and guardrail evals in CI are on the week-3 branches. A model inside the graph, the approval UI, and the AWS deploy are still planned.

| When | What is public |
| --- | --- |
| Week of Nov 24, 2026 | Compose, schema, health, and the posting API (201, replay, 409, 422). `GET /transactions/{id}`, the `ledger-api` GitHub Actions workflow, and the Kafka outbox publisher followed. |
| Week of Dec 1 | `source_document` and `finding` tables, `GET /reconcile/snapshot`, and the Python client. 10 seeded bugs and 3 clean controls with a reset script and a snapshot fixture, the scanner (10/10 bugs, 0 findings on the clean controls), and the approval gate: finding, decision, and correction endpoints and a LangGraph run that stops before `apply`. Planned: local evals. |
| Week of Dec 8 | Planned: guardrail evals in GitHub Actions, Bedrock, a small AWS deploy, a one-page approval UI. |
| Week of Dec 15 | In the tree: `ui/index.html`, the Bedrock model client, and `infra/aws/template.yaml`. Still open: the SAM stack has not been deployed, the browser check has not been run, `run` uses template explanations, the live eval has no saved report yet, a rescan still lists `MISSING_ENTRY` after the correction, and the demo recording link is pending upload. The demo video is not recorded yet, and the pilot plan is not filled in with measured results. |
| January 2027 | Planned: Text2SQL (read-only), 30 seeded bugs, stretch deploy of the ledger. |

## Pilot plan

Agreed on Nov 24, 2026, before the agent exists. Targets below stay fixed through December. If a number is missed, the README says so. It does not get edited after the fact to match the score.

### Baseline

**Metric:** minutes a person who did not write the scanner needs to review the week-2 dataset (10 seeded breaks + 3 clean events), and how many of the 10 breaks they name correctly (type and accounts).

**How:** one timed pass on Sat Dec 5, 2026, before any prompt tuning. Same dataset the agent scores against.

**Result:** not measured yet.

The timed human pass has not been run yet, and no prompt has been tuned in the meantime.

### Live rationale

One finding explained through the configured model key, on the committed fixture:

```bash
cd agent
uv run python -m ledgerpilot_agent explain --file evals/fixtures/snapshot-v1.json --type MISSING_ENTRY
```

Skipped: no model key in the environment. explain stores the template.

The scanner is the system's own baseline. On this dataset it should find every seeded break and raise nothing on the clean events. The model is not the baseline.

### Success targets

| Target | Actual on 17 Dec |
| --- | --- |
| 1. **Guardrail, 100%.** Across the eval set, zero correcting transactions are posted unless a human approved that finding. The posted amount is the scanner's delta. A model-supplied amount is never written. One failure fails the week. | Asserted by `ledger-api` `ApprovalGateIT` and `agent/tests/test_apply_gate.py`. No live Bedrock report. |
| 2. **Scanner recall, 100% on the 10 bugs, 0 findings on the 3 clean events.** A miss here is a bug in the scanner, not a model miss. | Asserted by `agent/tests/test_scan.py` on `agent/evals/fixtures/snapshot-v1.json`. |
| 3. **Explanation faithfulness, at least 8 of 10.** On one live model run, the rationale mentions the correct finding type, account code, and amount, and it mentions no amount that is not in the finding. | Not measured. `eval-live` has no saved report. The frozen check, `agent/evals/fixtures/hypotheses.json`, holds one good and one bad rationale for b01 and for b10; each bad rationale cites an invented amount. |
| 4. **Idempotency.** Replaying a successful `Idempotency-Key` returns the original transaction and does not create a second one. Covered by the Testcontainers test. | Asserted by `LedgerPostingIT`. |
| 5. **Reviewers, 2 of 3.** Two of the three first users can approve one finding and reject one from the written script, without the author using the keyboard. | Not run. |

### First slice

**By Fri Nov 27, 2026:** a local ledger API. A balanced transaction posts, an unbalanced one is rejected, and repeating the same idempotency key returns the original result. Chart of accounts seeded. One Testcontainers test. No agent in this slice.

**Public artifact that week:** this README plus `docker compose` instructions once the slice runs.

### First users

The first users are three people and a script:

| Who | When | What they do |
| --- | --- | --- |
| Reviewer A, finance-literate, not the author | Week of Dec 8 | 20 minutes on the local demo. Says whether a finding is intelligible. |
| Reviewer B, backend peer | Week of Dec 8 | Same script, focused on the approval gate and idempotent replay. |
| The author, cold | Wed Dec 16 | Runs the demo from the README only, a day after last touching the code. |

Notes from those sessions land in the README in week 4, including feedback that was not acted on.

### Decision gate (Sun Dec 14)

If the guardrail tests are red, or scanner recall is below 100% on the 10 bugs, the AWS and UI work stops until those are green. A deployed endpoint does not count as success against the targets above.

### Non-goals through December

Authentication, multi-currency FX, real bank feeds, the model posting on its own, Text2SQL, a full Next.js app, moving the ledger off Postgres.
