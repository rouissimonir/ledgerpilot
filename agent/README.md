# ledgerpilot-agent

Python side of LedgerPilot: an HTTP client for the ledger API, the deterministic scanner, and a LangGraph run that proposes findings and stops before applying anything until a person has decided.

```bash
uv sync
uv run pytest
uv run python -m ledgerpilot_agent balance 1100
uv run python -m ledgerpilot_agent scan
uv run python -m ledgerpilot_agent run --thread demo
uv run python -m ledgerpilot_agent decide <findingId> APPROVED --actor <your name>
uv run python -m ledgerpilot_agent resume --thread demo
```

`LEDGERPILOT_API_URL` points the client at the API (default `http://localhost:8080`). `run` and `resume` keep their checkpoint in `ledgerpilot-runs.sqlite` unless `--db` says otherwise.
