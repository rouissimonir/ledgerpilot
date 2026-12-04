# ledgerpilot-agent

Python side of LedgerPilot. Today it is an HTTP client for the ledger API and a small CLI.

```bash
uv sync
uv run pytest
uv run python -m ledgerpilot_agent balance 1100
```

`LEDGERPILOT_API_URL` points the client at the API (default `http://localhost:8080`).
