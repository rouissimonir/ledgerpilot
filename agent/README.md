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
