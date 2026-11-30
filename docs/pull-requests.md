# What each pull request did

Five stacked pull requests. Each one sits on the one below it. Read them from #8 up to #13. The closed pull requests (#1, #2, #4, #5, #7) are the same commits under the old branch names.

Nothing here publishes to Kafka. The outbox table exists and stays empty.

## [#8](https://github.com/rouissimonir/ledgerpilot/pull/8) — Add LedgerPilot plan and README skeleton

Branch `ledgerpilot-plan-9ff3`, based on `main`. Same work as closed #1.

Planning only. No application code, no build file, no Compose file.

- `docs/PLAN.md` is the build plan: module layout, the double-entry tables, the posting rules, success-only idempotency, the three Kafka topics, the agent graph, the eval split, the week-3 AWS cut, and the day-by-day checklist from Nov 24 through Dec 20. January is outlined and not started.
- `README.md` gets the project pitch and the pilot plan. The baseline result is left as "not measured yet" and stays that way.

## [#9](https://github.com/rouissimonir/ledgerpilot/pull/9) — Boot the ledger API with Postgres and Kafka

Branch `ledger-compose-skeleton-9ff3`, based on `ledgerpilot-plan-9ff3`. Same work as closed #2.

The stack boots. It does not post a transaction yet.

`docker compose up --build` starts three services:

- Postgres 16, database `ledgerpilot`, user `ledger`, password `ledger`, port 5432.
- `ledger-api`: Spring Boot 3.5.16 on Java 21. It waits until Postgres is healthy, then Flyway migrates. Readiness is `GET /actuator/health/readiness`.
- Kafka 4.4 in KRaft mode (no ZooKeeper) on `localhost:9092`. The API does not connect to it.

Flyway creates six tables and seeds the chart. Every account starts with a zero balance row.

| Code | Name | Type |
| --- | --- | --- |
| 1000 | Cash | ASSET |
| 1100 | Accounts receivable | ASSET |
| 2000 | Accounts payable | LIABILITY |
| 3000 | Owner equity | EQUITY |
| 4000 | Sales revenue | INCOME |
| 5000 | Operating expense | EXPENSE |
| 9999 | Suspense | ASSET |

`account`, `account_balance`, `transaction`, `posting`, `idempotency_record`, and `outbox` are all present. `transaction.idempotency_key` is unique. `external_ref` is indexed and not unique. Posting amounts are positive minor-unit bigints.

## [#11](https://github.com/rouissimonir/ledgerpilot/pull/11) — Post balanced transactions with idempotent replay

Branch `post-idempotent-transactions-407d`, based on `ledger-compose-skeleton-9ff3`. Same work as closed #4.

The posting API, still on JdbcTemplate. No JPA.

`POST /transactions` requires `Idempotency-Key` and a JSON body (`externalRef`, `description`, `occurredAt`, `postings`). A balanced journal commits the transaction, its postings, and the balance deltas in one database transaction, then stores the 201 body on `idempotency_record`. The stored body has no description. Description is saved on the transaction row and is not logged.

`GET /accounts/{code}/balance` reads `account_balance`. An unknown code is 404.

Rejections:

- Same key and same body: the stored 201 comes back, and nothing new is written.
- Same key and a different body: 409 `IDEMPOTENCY_CONFLICT`, including when that body would have been a 422. The first body stays.
- Validation failure (too few or too many postings, non-positive amount, unknown account, mixed currency, debits ≠ credits, amount overflow): 422, and the key is not consumed.
- Missing key, or a decimal or string `amountMinor`: 400 `MALFORMED_REQUEST`.

The idempotency check lives outside the posting transaction. A unique-key clash is caught there, then the winning row is read again. The request hash is SHA-256 of canonical JSON (description included, postings ordered by account code then side).

Unit tests only, no database: `RequestHasherTest` pins the sample digest, and `LedgerInvariantsTest` covers one pass and one failure for each rejection code.

## [#12](https://github.com/rouissimonir/ledgerpilot/pull/12) — Assert balanced post and idempotent replay

Branch `ledger-posting-it-c0ca`, based on `post-idempotent-transactions-407d`. Same work as closed #5.

The week-1 release test. No product redesign.

`LedgerPostingIT` boots the API on a random port against a Testcontainers Postgres 16. There is no `@Transactional` on the test and no test property pointing at localhost. Surefire runs both `**/*Test.java` and `**/*IT.java`. The Testcontainers dependencies are test-scoped and unversioned, so the Spring Boot parent supplies the versions.

Three cases, all on INV-1042 (1100 debit, 4000 credit, 150000 USD unless a case says otherwise):

1. The balanced post returns 201. The body has no description. The database has 1 transaction, 2 postings, 1 idempotency record, and 0 outbox rows. Balances: 1100 debit 150000, 4000 credit 150000, 1000 zero. Replaying the same key returns 201 with the same raw body string, and the counts stay put. Fields are parsed with Jackson because jsonb reorders keys.
2. A new key with the credit at 140000 returns 422 `UNBALANCED` and writes nothing. The same key with the balanced body then returns 201.
3. The same key with a different description returns 409 `IDEMPOTENCY_CONFLICT`. The stored description and the balances stay as they were.

`mvn -B test` runs `RequestHasherTest` (4), `LedgerInvariantsTest` (7), and `LedgerPostingIT` (3). 14 tests, 0 failures.

## [#13](https://github.com/rouissimonir/ledgerpilot/pull/13) — Match the README curls to the posting API

Branch `readme-posting-curls-c0ca`, based on `ledger-posting-it-c0ca`. Same work as closed #7.

`README.md` only, outside `## Pilot plan`. That section is unchanged, and the baseline is still "not measured yet".

The old line "It does not post transactions yet" is gone. The week-of-Nov-24 status row now says the posting API is up. The run section is the stranger pass:

1. `docker compose up --build -d --wait`
2. Readiness curl
3. Balances for 1100 and 4000 at 0
4. INV-1042 posted from a file, with `Content-Type: application/json`, `Idempotency-Key: inv-1042`, and `--data-binary`
5. Replay, then `cmp` of the two response files
6. Same key, changed description → 409
7. New key, credit 140000 → 422
8. New key, decimal `amountMinor` → 400
9. Balances after the successful post
10. A psql count query
11. `docker compose down`

The 201 body printed in the README is the body that post returned on that run. A reused key with a different body is 409 even if that body would be 422; a 422 does not consume the key. The API still does not publish to Kafka. `docker compose logs ledger-api` from that run does not contain `Invoice 1042`.
