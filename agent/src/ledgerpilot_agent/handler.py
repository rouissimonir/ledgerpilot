"""Lambda entry point behind the API Gateway HTTP API (payload format 2.0).

- ``POST /runs`` scans the bundled snapshot, explains each finding through the configured model
  (Bedrock Converse with the stack's guardrail in the cloud), and stores one run plus its findings.
- ``GET /findings`` lists stored findings through a field allowlist.
- ``POST /findings/{id}/decisions`` records APPROVED or REJECTED on the stored row. It never calls
  the ledger API and never applies a correction.

Every other route is 404. The raw event, the prompt, and the rationale are never logged: log lines
go through ``redact.log_event``, which keeps only allowlisted ids and amounts."""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ledgerpilot_agent.explain import Explanation, explain_finding
from ledgerpilot_agent.model import RationaleModel, model_from_env
from ledgerpilot_agent.redact import log_event
from ledgerpilot_agent.scan import scan
from ledgerpilot_agent.store import DecisionError, FindingStore, store_from_env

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

DECISIONS = ("APPROVED", "REJECTED")
MAX_ACTOR = 255
DECISION_PATH = re.compile(r"^/findings/([^/]+)/decisions$")
STOPS_THAT_BLOCK = ("guardrail_intervened", "content_filtered")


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


def load_snapshot(path: str | None = None) -> dict[str, Any]:
    """SNAPSHOT_PATH, else the snapshot-v1.json packaged next to this module."""
    chosen = path or os.environ.get("SNAPSHOT_PATH") or str(Path(__file__).with_name("snapshot-v1.json"))
    return json.loads(Path(chosen).read_text())


def model_id_of(model: RationaleModel | None) -> str:
    if model is None:
        return "template"
    return str(getattr(model, "model_id", None) or getattr(model, "model", None) or type(model).__name__)


def explain_one(finding: dict[str, Any], model: RationaleModel | None) -> tuple[Explanation, str]:
    """explain_finding, then the guardrail action. No model -> SKIPPED. A Converse reply -> its stop
    reason (guardrail_intervened when the guardrail blocked). A failed call -> FALLBACK. Otherwise NONE."""
    if model is None:
        return explain_finding(finding, None), "SKIPPED"
    explanation = explain_finding(finding, model)
    stop = getattr(model, "last_stop_reason", None)
    if stop:
        return explanation, str(stop)
    if explanation.error is not None:
        return explanation, "FALLBACK"
    return explanation, "NONE"


def start_run(
    store: FindingStore,
    model: RationaleModel | None,
    snapshot: dict[str, Any],
    log: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    run_id = str(uuid.uuid4())
    model_id = model_id_of(model)
    stored: list[dict[str, Any]] = []
    for found in scan(snapshot):
        finding = found.to_dict()
        explanation, guardrail_action = explain_one(finding, model)
        item = {
            "findingId": str(uuid.uuid4()),
            "runId": run_id,
            "type": finding["type"],
            "accountCodes": list(finding["accountCodes"]),
            "amountMinor": int(finding["amountMinor"]),
            "currency": finding["currency"],
            "evidence": finding["evidence"],
            "rationale": explanation.text,
            "source": explanation.source,
            "status": "PROPOSED",
            "modelId": model_id,
            "guardrailAction": guardrail_action,
        }
        store.put_finding(item)
        stored.append(item)
        log({**item, "findingType": item["type"]})
    store.put_run({
        "runId": run_id,
        "findingIds": [item["findingId"] for item in stored],
        "findingCount": len(stored),
        "modelId": model_id,
        "createdAt": datetime.now(UTC).isoformat(),
    })
    log({"runId": run_id, "modelId": model_id})
    return respond(201, {"runId": run_id, "findings": [public(item) for item in stored]})


def parse_decision(raw: Any) -> tuple[str, str] | None:
    """The same rules as the ledger's decision body: APPROVED or REJECTED, and a 1-255 char actor."""
    if not isinstance(raw, str):
        return None
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    decision, actor = body.get("decision"), body.get("actor")
    if decision not in DECISIONS or not isinstance(actor, str):
        return None
    actor = actor.strip()
    if not actor or len(actor) > MAX_ACTOR:
        return None
    return decision, actor


def record_decision(
    event: dict[str, Any],
    finding_id: str,
    store: FindingStore,
    log: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    parsed = parse_decision(event.get("body"))
    if parsed is None:
        return respond(400, {"code": "MALFORMED_REQUEST", "message": "decision must be APPROVED or REJECTED with an actor"})
    decision, actor = parsed
    try:
        item = store.decide(finding_id, decision, actor, datetime.now(UTC).isoformat())
    except DecisionError as error:
        message = "finding not found" if error.status == 404 else "finding is already decided"
        return respond(error.status, {"code": error.code, "message": message})
    log({"findingId": finding_id, "decision": decision, "runId": item.get("runId")})
    return respond(200, {"findingId": finding_id, "status": item["status"], "actor": item["actor"]})


def handle(
    event: dict[str, Any],
    *,
    store: FindingStore,
    model: RationaleModel | None = None,
    snapshot: dict[str, Any] | Callable[[], dict[str, Any]] | None = None,
    log: Callable[[dict[str, Any]], dict[str, Any]] = log_event,
) -> dict[str, Any]:
    """API Gateway HTTP API payload 2.0 response: statusCode, content-type, JSON body."""
    method, path = route_of(event)
    if method == "GET" and path == "/findings":
        return respond(200, {"findings": [public(item) for item in store.list_findings()]})
    if method == "POST" and path == "/runs":
        data = snapshot() if callable(snapshot) else snapshot
        return start_run(store, model, data if data is not None else load_snapshot(), log)
    match = DECISION_PATH.match(path)
    if method == "POST" and match:
        finding_id = (event.get("pathParameters") or {}).get("id") or match.group(1)
        return record_decision(event, finding_id, store, log)
    return respond(404, {"error": "NOT_FOUND"})


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Credentials are the function role. The model comes from BEDROCK_MODEL_ID and the guardrail
    settings the stack puts in the environment."""
    return handle(event, store=store_from_env(), model=model_from_env(), snapshot=load_snapshot)
