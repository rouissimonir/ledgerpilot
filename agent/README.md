# ledgerpilot-agent

Python side of LedgerPilot: an HTTP client for the ledger API, the deterministic scanner, and a LangGraph run that proposes findings and stops before applying anything until a person has decided.

```bash
uv sync
uv run pytest
uv run python -m ledgerpilot_agent balance 1100
uv run python -m ledgerpilot_agent scan
uv run python -m ledgerpilot_agent explain --type MISSING_ENTRY --file evals/fixtures/snapshot-v1.json
uv run python -m ledgerpilot_agent run --thread demo
uv run python -m ledgerpilot_agent decide <findingId> APPROVED --actor <your name>
uv run python -m ledgerpilot_agent resume --thread demo
```

`LEDGERPILOT_API_URL` points the client at the API (default `http://localhost:8080`). `run` and `resume` keep their checkpoint in `ledgerpilot-runs.sqlite` unless `--db` says otherwise.

`explain` scans, picks the first finding of that type, and prints `{type, accountCodes, amountMinor, currency, rationale, source}`. It uses the first key it finds among `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` / `GOOGLE_API_KEY`, and `GROQ_API_KEY`; `LEDGERPILOT_MODEL` overrides that provider's default model. With no key, or when the call fails or returns nothing, it prints the template and `"source": "template"`. The prompt carries only the type, account codes, amount, currency, and evidence ids. `run` and `resume` always use the template.

`explain` can also call Amazon Bedrock through the Converse API. Set `BEDROCK_MODEL_ID` (a model or inference profile id; it wins over the API keys above), or set only `AWS_PROFILE` to use the default `global.amazon.nova-2-lite-v1:0`. `AWS_REGION` picks the region, and `BEDROCK_GUARDRAIL_ID` with an optional `BEDROCK_GUARDRAIL_VERSION` (default `DRAFT`) attaches a guardrail. Credentials come from the AWS profile or the default credential chain; the agent never reads or stores keys. boto3 is optional: run `uv sync --group bedrock` first. The tests use a fake client; the live Bedrock call has not been run yet. A failed call, a guardrail block, or text that cites another amount stores the template.
