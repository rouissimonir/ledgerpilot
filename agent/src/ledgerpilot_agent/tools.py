"""HTTP calls against the ledger API.

Only ids, account codes, sides, minor-unit amounts, currencies, and dates cross this boundary.
The API never returns descriptions, and nothing here asks for them. The agent can propose a
finding and ask for an approved one to be applied; it has no call that records a decision for
itself, and the correction call sends no amount, account, or key.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

DEFAULT_BASE_URL = "http://localhost:8080"


class LedgerApiError(RuntimeError):
    """A non-2xx answer from the ledger API, carrying its error code."""

    def __init__(self, status_code: int, code: str | None, message: str | None) -> None:
        super().__init__(f"{status_code} {code or 'ERROR'}: {message or ''}".strip())
        self.status_code = status_code
        self.code = code


class LedgerClient:
    """Thin client. Pass an ``httpx.Client`` so tests can swap in a ``MockTransport``."""

    def __init__(self, base_url: str | None = None, http: httpx.Client | None = None) -> None:
        self.base_url = (base_url or os.environ.get("LEDGERPILOT_API_URL") or DEFAULT_BASE_URL).rstrip("/")
        self._http = http or httpx.Client(timeout=10.0)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> LedgerClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def get_balance(self, account_code: str) -> dict[str, Any]:
        return self._get(f"/accounts/{account_code}/balance")

    def get_transaction(self, transaction_id: str) -> dict[str, Any]:
        return self._get(f"/transactions/{transaction_id}")

    def get_snapshot(self) -> dict[str, Any]:
        return self._get("/reconcile/snapshot")

    def propose_finding(self, run_id: str, finding: dict[str, Any], rationale: str) -> dict[str, Any]:
        body = {
            "runId": run_id,
            "type": finding["type"],
            "accountCodes": finding["accountCodes"],
            "amountMinor": finding["amountMinor"],
            "currency": finding["currency"],
            "evidence": finding["evidence"],
            "rationale": rationale,
        }
        return _json_or_raise(self._http.post(self.base_url + "/findings", json=body))

    def get_finding(self, finding_id: str) -> dict[str, Any]:
        return self._get(f"/findings/{finding_id}")

    def decide(self, finding_id: str, decision: str, actor: str) -> dict[str, Any]:
        """For the CLI a person runs. The graph never calls this."""
        body = {"decision": decision, "actor": actor}
        return _json_or_raise(self._http.post(self.base_url + f"/findings/{finding_id}/decisions", json=body))

    def correct(self, finding_id: str) -> dict[str, Any]:
        # Empty body on purpose: the server builds the repair from the stored finding.
        return _json_or_raise(self._http.post(self.base_url + f"/findings/{finding_id}/correction", json={}))

    def _get(self, path: str) -> dict[str, Any]:
        response = self._http.get(self.base_url + path)
        return _json_or_raise(response)


def _json_or_raise(response: httpx.Response) -> dict[str, Any]:
    if response.is_success:
        return response.json()
    code = message = None
    try:
        body = response.json()
        code, message = body.get("code"), body.get("message")
    except ValueError:
        pass
    raise LedgerApiError(response.status_code, code, message)
