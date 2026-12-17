# Demo script

Muted walkthrough of the local LedgerPilot flow, about 5 minutes 20 seconds. It runs against the code on `feat/eval-live` plus this docs commit.

- Timestamps below are rehearsal estimates. Update them to match the kept take after recording.
- The ledger API runs on http://localhost:8080. Amounts are integer minor units (150000 is 1500.00 USD).
- Finding ids and transaction ids change on every reset. Read finding ids from `/tmp/run.jsonl`; do not reuse the sample ids in the README.
- Explanations use the fixed template. No model key is set during the recording.

## Before recording (off camera)

From the repository root, clear every model and AWS setting so `explain` falls back to the template:

```bash
unset OPENAI_API_KEY ANTHROPIC_API_KEY GEMINI_API_KEY GOOGLE_API_KEY GROQ_API_KEY
unset BEDROCK_MODEL_ID BEDROCK_GUARDRAIL_ID BEDROCK_GUARDRAIL_VERSION
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE
export PS1='$ '
```

Warm the stack and the Python environment:

```bash
docker compose up --build -d --wait
cd agent && uv sync --locked && cd ..
```

Dry-run the whole script once. Use one terminal at the repository root, an 18–20 pt font, and Do Not Disturb on.

## 0:00–0:25 — What is running

Show the diagram under `### Reconciliation agent` in `README.md`:

```mermaid
flowchart LR
  load_snapshot --> scan --> explain --> propose --> interrupt["interrupt before apply"]
  interrupt --> apply --> summarize
```

On screen: a deterministic scanner finds the breaks, the explanation step writes one line per finding, and the graph stops before `apply` until a person approves or rejects each finding.

## 0:25–0:40 — API is up

```bash
curl -sS http://localhost:8080/actuator/health/readiness
```

```json
{"status":"UP"}
```

## 0:40–1:25 — Post, then replay

Save the invoice:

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
```

Post it with `Idempotency-Key: inv-1042`:

```bash
curl -sS -o inv-1042.post.json -w '%{http_code}\n' \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: inv-1042' \
  --data-binary @inv-1042.json \
  http://localhost:8080/transactions
```

```text
201
```

Replay the same file and key, then compare the raw bytes:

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

## 1:25–2:05 — Reset, then seed check

```bash
bash scripts/reset-ledger.sh
```

The reset drops the Compose volumes, rebuilds the stack, and loads b01–b10 and c01–c03. It takes a while, so the recording cuts it. Put the measured time in the cut note:

> Reset takes <elapsed>s; cut here.

The last line printed is:

```text
bad=10 good=3
```

## 2:05–2:35 — Seeded bug b01

```bash
cd agent
uv run python -m ledgerpilot_agent balance 1100
uv run python -m ledgerpilot_agent scan | jq -c 'select(.type=="BALANCE_DRIFT")'
```

```text
{"accountCode": "1100", "debitMinor": 1240499, "creditMinor": 80000}
{"type":"BALANCE_DRIFT","accountCodes":["1100"],"amountMinor":500,"currency":"USD","evidence":{"transactionIds":[],"sourceDocumentIds":[]}}
```

1100's stored debit is 1240499: the 1239999 its postings add up to, plus b01's 500.

## 2:35–3:05 — Explain b10, template only

```bash
uv run python -m ledgerpilot_agent explain --file evals/fixtures/snapshot-v1.json --type MISSING_ENTRY
```

```text
no model key set; using template
{"type": "MISSING_ENTRY", "accountCodes": ["2000", "1000"], "amountMinor": 12000, "currency": "USD", "rationale": "MISSING_ENTRY on 2000, 1000 for 12000 USD", "source": "template"}
```

The first line goes to stderr. `"source": "template"` shows that no model wrote this rationale.

## 3:05–4:25 — Reject b03, approve b10, one correction

Row counts before the run, from the repository root:

```bash
cd ..
docker compose exec -T postgres psql -U ledger -d ledgerpilot -tA -c \
  "SELECT (SELECT count(*) FROM transaction), (SELECT count(*) FROM posting);"
```

```text
13|26
```

Run the graph. It scans, proposes the ten findings, and stops before `apply`:

```bash
cd agent
rm -f ledgerpilot-runs.sqlite
uv run python -m ledgerpilot_agent run --thread demo > /tmp/run.jsonl
cat /tmp/run.jsonl
```

`/tmp/run.jsonl` holds ten lines, one per finding. The last line is printed on stderr:

```text
{"findingId": "…", "type": "BALANCE_DRIFT", "accountCodes": ["1100"], "amountMinor": 500, "currency": "USD"}
...
{"findingId": "…", "type": "MISSING_ENTRY", "accountCodes": ["2000", "1000"], "amountMinor": 12000, "currency": "USD"}
stopped before apply; record decisions, then resume --thread demo
```

Nothing is posted yet. Repeat the count query from the repository root (`cd ..` first); it is still `13|26`.

Pull the b03 (`DUPLICATE_EVENT`) and b10 (`MISSING_ENTRY`) finding ids from this run, then reject b03 and approve b10 as a named reviewer:

```bash
cd agent
DUP=$(jq -r 'select(.type=="DUPLICATE_EVENT") | .findingId' /tmp/run.jsonl)
MISSING=$(jq -r 'select(.type=="MISSING_ENTRY") | .findingId' /tmp/run.jsonl)
uv run python -m ledgerpilot_agent decide "$DUP" REJECTED --actor reviewer
uv run python -m ledgerpilot_agent decide "$MISSING" APPROVED --actor reviewer
uv run python -m ledgerpilot_agent resume --thread demo
```

```text
{"findingId": "…", "status": "REJECTED", "actor": "reviewer"}
{"findingId": "…", "status": "APPROVED", "actor": "reviewer"}
{"findingId": "…", "outcome": "PROPOSED"}
...
{"findingId": "…", "outcome": "REJECTED"}
...
{"findingId": "…", "outcome": "CORRECTED"}
{"proposed": 10, "PROPOSED": 8, "REJECTED": 1, "CORRECTED": 1}
```

Exactly one finding ends `CORRECTED`: b10. The eight undecided findings stay `PROPOSED`.

```bash
cd ..
docker compose exec -T postgres psql -U ledger -d ledgerpilot -tA -c \
  "SELECT (SELECT count(*) FROM transaction), (SELECT count(*) FROM posting);"
```

```text
14|28
```

One new journal with two postings, built by the server from the stored finding.

## 4:25–5:05 — Local agent tests

```bash
cd agent
uv run pytest tests/test_scan.py tests/test_faithfulness.py tests/test_apply_gate.py
```

```text
<N> passed
```

These cover scanner recall, the faithfulness scorer on the frozen rationales, and the approval gate in the graph. Fill in `<N>` from the take.

## 5:05–5:20 — Scoreboard

Show `### Success targets` in `README.md`, including the `Actual on 17 Dec` column.

After recording: `docker compose down`.
