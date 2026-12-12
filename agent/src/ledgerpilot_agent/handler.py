"""Lambda entry point behind the API Gateway HTTP API (payload format 2.0).

``GET /findings`` lists stored findings through a field allowlist. ``POST /runs`` and
``POST /findings/{id}/decisions`` are declared but not implemented yet. Every other route is 404.
The raw event is never logged: its body can carry free text."""

from __future__ import annotations

import json
import re
from typing import Any

from ledgerpilot_agent.store import FindingStore, store_from_env

# The fields a finding may carry in an API response. Anything else on the item is dropped.
PUBLIC_FIELDS = (
    "findingId",
    "runId",
    "type",
    "status",
    "accountCodes",
    "amountMinor",
    "currency",
    "rationale",
    "source",
    "decision",
    "actor",
    "decidedAt",
)

DECISION_PATH = re.compile(r"^/findings/([^/]+)/decisions$")


def public(item: dict[str, Any]) -> dict[str, Any]:
    return {key: item[key] for key in PUBLIC_FIELDS if key in item}


def respond(status: int, body: Any) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body, sort_keys=True),
    }


def route_of(event: dict[str, Any]) -> tuple[str, str]:
    method = event.get("requestContext", {}).get("http", {}).get("method", "")
    return method.upper(), event.get("rawPath", "")


def handle(event: dict[str, Any], *, store: FindingStore) -> dict[str, Any]:
    method, path = route_of(event)
    if method == "GET" and path == "/findings":
        return respond(200, {"findings": [public(item) for item in store.list_findings()]})
    if method == "POST" and (path == "/runs" or DECISION_PATH.match(path)):
        return respond(501, {"error": "NOT_IMPLEMENTED"})
    return respond(404, {"error": "NOT_FOUND"})


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return handle(event, store=store_from_env())
