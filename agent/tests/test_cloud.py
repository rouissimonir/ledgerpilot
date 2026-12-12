import json
import logging
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import yaml
from test_bedrock import FakeConverse

from ledgerpilot_agent.explain import template as rationale_template
from ledgerpilot_agent.handler import handle, load_snapshot
from ledgerpilot_agent.model import BedrockModel, finding_prompt
from ledgerpilot_agent.scan import scan
from ledgerpilot_agent.tools import LedgerClient
from ledgerpilot_agent.redact import LOG_ALLOWLIST, allow, log_event
from ledgerpilot_agent.store import DynamoFindingStore, store_from_env

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "infra" / "aws" / "template.yaml"
SAMCONFIG = ROOT / "infra" / "aws" / "samconfig.toml"


class FakeTable:
    """Stands in for a boto3 DynamoDB Table. Query honours the listing index and pages twice."""

    def __init__(self, key, items=None, page_size=None):
        self.key = key
        self.items = {item[key]: dict(item) for item in items or []}
        self.queries: list[dict] = []
        self.page_size = page_size

    def query(self, **request):
        self.queries.append(request)
        pk = request["ExpressionAttributeValues"][":pk"]
        rows = sorted((item for item in self.items.values() if item.get("listPk") == pk), key=lambda i: i[self.key])
        start = request.get("ExclusiveStartKey")
        if start:
            rows = [row for row in rows if row[self.key] > start[self.key]]
        if self.page_size and len(rows) > self.page_size:
            page = rows[: self.page_size]
            return {"Items": [dict(row) for row in page], "LastEvaluatedKey": {self.key: page[-1][self.key]}}
        return {"Items": [dict(row) for row in rows]}


class ConditionFailed(Exception):
    """Shaped like botocore's ClientError for a failed condition."""

    response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class Throttled(Exception):
    response = {"Error": {"Code": "ProvisionedThroughputExceededException"}}


def _put_item(self, Item):  # noqa: N803 - boto3's spelling
    for value in Item.values():
        assert not isinstance(value, float), "DynamoDB rejects floats"
    self.items[Item[self.key]] = json.loads(json.dumps(Item))


def _get_item(self, Key):  # noqa: N803
    item = self.items.get(Key[self.key])
    return {"Item": dict(item)} if item is not None else {}


def _update_item(self, Key, ExpressionAttributeValues, ReturnValues, **request):  # noqa: N803
    self.updates.append(request)
    if self.fail_with is not None:
        raise self.fail_with
    item = self.items.get(Key[self.key])
    if item is None or item.get("status") != ExpressionAttributeValues[":proposed"]:
        raise ConditionFailed()
    item.update(status=ExpressionAttributeValues[":decision"], decision=ExpressionAttributeValues[":decision"],
                actor=ExpressionAttributeValues[":actor"], decidedAt=ExpressionAttributeValues[":decidedAt"])
    return {"Attributes": dict(item)}


FakeTable.put_item = _put_item
FakeTable.get_item = _get_item
FakeTable.update_item = _update_item
FakeTable.updates = None
FakeTable.fail_with = None


class FakeDynamo:
    def __init__(self, findings=None, page_size=None):
        self.tables = {
            "findings": FakeTable("findingId", findings, page_size),
            "runs": FakeTable("runId"),
        }
        for table in self.tables.values():
            table.updates = []

    def Table(self, name):  # noqa: N802 - boto3's spelling
        return self.tables[name]


def event(method, path, body=None):
    return {"rawPath": path, "requestContext": {"http": {"method": method}}, "body": body}


def store(dynamo):
    return DynamoFindingStore(dynamo, "findings", "runs")


def test_empty_list_is_a_query_on_the_listing_index():
    dynamo = FakeDynamo()
    response = handle(event("GET", "/findings"), store=store(dynamo))
    assert response["statusCode"] == 200
    assert response["headers"]["content-type"] == "application/json"
    assert json.loads(response["body"]) == {"findings": []}
    (query,) = dynamo.tables["findings"].queries
    assert query["IndexName"] == "listing"
    assert query["KeyConditionExpression"] == "listPk = :pk"
    assert query["ExpressionAttributeValues"] == {":pk": "FINDING"}


def test_listed_items_keep_only_public_fields_and_amounts_are_ints():
    item = {"findingId": "f-1", "listPk": "FINDING", "runId": "r-1", "type": "MISSING_ENTRY",
            "accountCodes": ["2000", "1000"], "amountMinor": Decimal("12000"), "currency": "USD",
            "rationale": "MISSING_ENTRY on 2000, 1000 for 12000 USD", "status": "PROPOSED",
            "description": "Invoice for ACME", "memo": "call the vendor", "prompt": "You explain"}
    response = handle(event("GET", "/findings"), store=store(FakeDynamo([item])))
    (finding,) = json.loads(response["body"])["findings"]
    assert finding["findingId"] == "f-1"
    assert finding["type"] == "MISSING_ENTRY"
    assert finding["amountMinor"] == 12000 and isinstance(finding["amountMinor"], int)
    assert finding["rationale"].startswith("MISSING_ENTRY")
    for key in ("description", "memo", "prompt", "listPk"):
        assert key not in finding


def test_listing_follows_every_page():
    items = [{"findingId": f"f-{n}", "listPk": "FINDING", "amountMinor": n} for n in range(5)]
    dynamo = FakeDynamo(items, page_size=2)
    response = handle(event("GET", "/findings"), store=store(dynamo))
    assert [f["findingId"] for f in json.loads(response["body"])["findings"]] == [f"f-{n}" for n in range(5)]
    assert len(dynamo.tables["findings"].queries) == 3


SNAPSHOT = json.loads((ROOT / "agent" / "evals" / "fixtures" / "snapshot-v1.json").read_text())


class Recorder:
    def __init__(self):
        self.lines: list[dict] = []
        self.raw: list[str] = []

    def __call__(self, record):
        line = allow(record)
        self.lines.append(line)
        self.raw.append(json.dumps(line, sort_keys=True))
        return line


def run(dynamo, model, log=None):
    log = log or Recorder()
    response = handle(event("POST", "/runs", json.dumps({"description": "Invoice 1042", "memo": "m"})),
                      store=store(dynamo), model=model, snapshot=SNAPSHOT, log=log)
    return response, log


def test_a_run_stores_one_run_and_every_scanner_finding():
    dynamo = FakeDynamo()
    response, log = run(dynamo, BedrockModel("m", client=FakeConverse()))
    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    expected = [f.to_dict() for f in scan(SNAPSHOT)]
    assert len(expected) == 10
    assert [(f["type"], f["accountCodes"], f["amountMinor"]) for f in body["findings"]] == [
        (f["type"], f["accountCodes"], f["amountMinor"]) for f in expected]

    (run_item,) = dynamo.tables["runs"].items.values()
    assert run_item["runId"] == body["runId"]
    assert run_item["findingIds"] == [f["findingId"] for f in body["findings"]]
    assert run_item["findingCount"] == 10 and run_item["modelId"] == "m"

    stored = dynamo.tables["findings"].items
    assert len(stored) == 10
    for item in stored.values():
        assert item["status"] == "PROPOSED" and item["listPk"] == "FINDING" and item["runId"] == body["runId"]
        assert isinstance(item["amountMinor"], int)
        for key in ("description", "memo", "prompt"):
            assert key not in json.dumps(item)

    assert len(log.lines) == 11  # one per finding, one for the run
    assert log.lines[-1] == {"runId": body["runId"], "modelId": "m"}
    for line in log.lines:
        assert set(line) <= set(LOG_ALLOWLIST)
    for raw in log.raw:
        for text in ("description", "memo", "prompt", "rationale", "Invoice", "evidence"):
            assert text not in raw


def test_a_reply_citing_another_amount_stores_the_template():
    dynamo = FakeDynamo()
    response, _ = run(dynamo, BedrockModel("m", client=FakeConverse(text="Off by 99999 USD.")))
    for finding in json.loads(response["body"])["findings"]:
        assert finding["source"] == "template"
        assert finding["rationale"] == rationale_template(finding)


def test_a_guardrail_block_stores_the_template_and_logs_the_action_not_the_prompt():
    dynamo = FakeDynamo()
    model = BedrockModel("m", guardrail_id="gr-1", client=FakeConverse(stop="guardrail_intervened"))
    response, log = run(dynamo, model)
    findings = json.loads(response["body"])["findings"]
    assert {f["source"] for f in findings} == {"template"}
    assert {line["guardrailAction"] for line in log.lines if "findingId" in line} == {"guardrail_intervened"}
    prompts = [finding_prompt(f.to_dict()) for f in scan(SNAPSHOT)]
    joined = "\n".join(log.raw)
    for prompt in prompts:
        assert prompt not in joined
    assert "You explain" not in joined


def test_without_a_model_the_run_still_stores_the_template():
    dynamo = FakeDynamo()
    response, log = run(dynamo, None)
    assert response["statusCode"] == 201
    assert {line.get("guardrailAction") for line in log.lines if "findingId" in line} == {"SKIPPED"}


def test_listing_returns_the_rows_a_run_wrote():
    dynamo = FakeDynamo()
    assert json.loads(handle(event("GET", "/findings"), store=store(dynamo))["body"]) == {"findings": []}
    response, _ = run(dynamo, BedrockModel("m", client=FakeConverse()))
    ids = sorted(f["findingId"] for f in json.loads(response["body"])["findings"])
    listed = json.loads(handle(event("GET", "/findings"), store=store(dynamo))["body"])["findings"]
    assert sorted(f["findingId"] for f in listed) == ids
    assert all("evidence" not in f and "listPk" not in f for f in listed)


def decide(dynamo, finding_id, body, log=None):
    payload = body if isinstance(body, str) else json.dumps(body)
    request = event("POST", f"/findings/{finding_id}/decisions", payload)
    request["pathParameters"] = {"id": finding_id}
    return handle(request, store=store(dynamo), log=log or Recorder())


def seeded():
    dynamo = FakeDynamo()
    response, _ = run(dynamo, None)
    return dynamo, [f["findingId"] for f in json.loads(response["body"])["findings"]]


def test_a_decision_updates_the_row_and_never_calls_the_ledger(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the cloud decision must not reach the ledger")

    monkeypatch.setattr(httpx.Client, "post", refuse)
    monkeypatch.setattr(httpx.Client, "get", refuse)
    monkeypatch.setattr(LedgerClient, "decide", refuse)
    monkeypatch.setattr(LedgerClient, "correct", refuse)

    dynamo, ids = seeded()
    approved, rejected = ids[0], ids[1]
    log = Recorder()
    response = decide(dynamo, approved, {"decision": "APPROVED", "actor": "  monir "}, log)
    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {"findingId": approved, "status": "APPROVED", "actor": "monir"}
    row = dynamo.tables["findings"].items[approved]
    assert (row["status"], row["decision"], row["actor"]) == ("APPROVED", "APPROVED", "monir")
    assert row["decidedAt"]
    assert log.lines == [{"findingId": approved, "decision": "APPROVED", "runId": row["runId"]}]

    before = dict(row)
    again = decide(dynamo, approved, {"decision": "REJECTED", "actor": "someone"})
    assert again["statusCode"] == 409
    assert json.loads(again["body"])["code"] == "DECISION_CONFLICT"
    assert dynamo.tables["findings"].items[approved] == before

    assert decide(dynamo, rejected, {"decision": "REJECTED", "actor": "monir"})["statusCode"] == 200
    assert dynamo.tables["findings"].items[rejected]["status"] == "REJECTED"
    assert decide(dynamo, rejected, {"decision": "REJECTED", "actor": "monir"})["statusCode"] == 409
    assert "CORRECTED" not in json.dumps(list(dynamo.tables["findings"].items.values()))


def test_unknown_and_malformed_decisions():
    dynamo, ids = seeded()
    assert decide(dynamo, "no-such-id", {"decision": "APPROVED", "actor": "monir"})["statusCode"] == 404
    for body in ({"decision": "APPROVED", "actor": "  "}, {"decision": "MAYBE", "actor": "monir"},
                 {"decision": "APPROVED"}, {"decision": "APPROVED", "actor": "x" * 256}, "not json", "[]"):
        response = decide(dynamo, ids[0], body)
        assert response["statusCode"] == 400, body
        assert json.loads(response["body"])["code"] == "MALFORMED_REQUEST"
    assert dynamo.tables["findings"].items[ids[0]]["status"] == "PROPOSED"


def test_other_dynamo_errors_are_not_reported_as_conflicts():
    dynamo, ids = seeded()
    dynamo.tables["findings"].fail_with = Throttled()
    with pytest.raises(Throttled):
        decide(dynamo, ids[0], {"decision": "APPROVED", "actor": "monir"})


def test_the_bundled_snapshot_is_the_eval_fixture(tmp_path, monkeypatch):
    copy = tmp_path / "snapshot-v1.json"
    copy.write_text(json.dumps(SNAPSHOT))
    monkeypatch.setenv("SNAPSHOT_PATH", str(copy))
    assert load_snapshot() == SNAPSHOT
    recipe = "\n".join(line for line in (ROOT / "agent" / "Makefile").read_text().splitlines()
                       if line.startswith("\t"))
    assert "evals/fixtures/snapshot-v1.json" in recipe
    assert "httpx==" in recipe and "langgraph" not in recipe and "boto3" not in recipe


def test_unknown_routes_and_the_correction_path_are_404():
    for method, path in (("POST", "/findings/abc/correction"), ("GET", "/runs"), ("DELETE", "/findings"),
                         ("GET", "/reconcile/snapshot")):
        response = handle(event(method, path), store=store(FakeDynamo()))
        assert response["statusCode"] == 404
        assert json.loads(response["body"]) == {"error": "NOT_FOUND"}


def test_allow_keeps_only_allowlisted_keys_and_does_not_add_any():
    assert allow({"prompt": "secret", "description": "d", "findingId": "f", "amountMinor": 1}) == {
        "findingId": "f", "amountMinor": 1}
    assert allow({"runId": "r", "modelId": "m"}) == {"runId": "r", "modelId": "m"}


def test_log_event_writes_one_allowlisted_json_line(caplog):
    record = {"runId": "r", "findingId": "f", "findingType": "MISSING_ENTRY", "accountCodes": ["2000", "1000"],
              "amountMinor": 12000, "currency": "USD", "description": "Invoice for ACME", "memo": "m",
              "prompt": "You explain", "rationale": "because", "evidence": {"memo": "x"}}
    before = json.dumps(record, sort_keys=True)
    with caplog.at_level(logging.INFO, logger="ledgerpilot.cloud"):
        line = log_event(record)
    (logged,) = [r.getMessage() for r in caplog.records if r.name == "ledgerpilot.cloud"]
    assert set(json.loads(logged)) <= set(LOG_ALLOWLIST)
    assert json.loads(logged) == line
    for text in ("Invoice", "memo", "prompt", "rationale", "because", "evidence"):
        assert text not in logged
    assert json.dumps(record, sort_keys=True) == before  # the input is not changed


def test_handler_import_needs_no_boto3_graph_or_ledger_client():
    # A fresh interpreter, so modules other tests imported do not count.
    code = (
        "import sys; sys.modules['boto3'] = None\n"
        "import ledgerpilot_agent.handler\n"
        "banned = ['langgraph', 'ledgerpilot_agent.tools', 'ledgerpilot_agent.graph', 'ledgerpilot_agent.cli']\n"
        "print([name for name in banned if name in sys.modules])\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                            env={**os.environ, "PYTHONPATH": str(ROOT / "agent" / "src")})
    assert result.stdout.strip() == "[]"
    source = (ROOT / "agent" / "src" / "ledgerpilot_agent" / "handler.py").read_text()
    assert "/correction" not in source
    assert "LEDGERPILOT_API_URL" not in source


def test_store_from_env_uses_the_given_resource_and_the_table_names():
    dynamo = FakeDynamo()
    built = store_from_env({"FINDINGS_TABLE": "findings", "RUNS_TABLE": "runs"}, dynamo=dynamo)
    assert built.list_findings() == []


# --- template checks -------------------------------------------------------------------------

class CfnLoader(yaml.SafeLoader):
    """Reads CloudFormation short-form tags (!Ref, !Sub, !GetAtt) as plain dicts."""


def _tag(loader, suffix, node):
    name = "Ref" if suffix == "Ref" else f"Fn::{suffix}"
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
        if suffix == "GetAtt":
            value = value.split(".", 1)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    return {name: value}


CfnLoader.add_multi_constructor("!", _tag)


def template():
    return yaml.load(TEMPLATE.read_text(), Loader=CfnLoader)  # noqa: S506 - SafeLoader subclass


def statements(doc):
    role = doc["Resources"]["AgentRole"]["Properties"]
    return [s for policy in role["Policies"] for s in policy["PolicyDocument"]["Statement"]]


def test_role_resources_are_scoped_arns_and_there_is_no_scan():
    doc = template()
    found = statements(doc)
    assert found
    for statement in found:
        assert statement["Effect"] == "Allow"
        assert isinstance(statement["Resource"], list) and statement["Resource"]
        for resource in statement["Resource"]:
            assert resource != "*"
            assert isinstance(resource, dict), resource  # every ARN is built from the stack's own resources
    actions = {a for s in found for a in s["Action"]}
    assert actions == {"bedrock:InvokeModel", "bedrock:ApplyGuardrail", "dynamodb:GetItem", "dynamodb:PutItem",
                       "dynamodb:UpdateItem", "dynamodb:Query", "logs:CreateLogStream", "logs:PutLogEvents"}
    guardrail = next(s for s in found if "bedrock:ApplyGuardrail" in s["Action"])
    assert guardrail["Resource"] == [{"Fn::GetAtt": ["Guardrail", "GuardrailArn"]}]
    assert "dynamodb:Query" in actions
    assert not any(a.endswith(":*") or a == "*" for a in actions)
    assert "dynamodb:Scan" not in actions
    assert "logs:CreateLogGroup" not in actions
    assert "ManagedPolicyArns" not in doc["Resources"]["AgentRole"]["Properties"]


def test_template_text_has_no_keys_profile_scan_or_network():
    text = TEMPLATE.read_text() + SAMCONFIG.read_text()
    for banned in ("dynamodb:Scan", "AWS_ACCESS_KEY", "AWS_SECRET", "AWS_SESSION_TOKEN", "AWS_PROFILE",
                   'Resource: "*"', "Resource: '*'", "LEDGERPILOT_API_URL", "VpcConfig", "AWS::EC2::VPC",
                   "AWS::RDS::DBInstance", "parameter_overrides", "BudgetEmail ="):
        assert banned not in text, banned


def test_function_uses_the_explicit_role_and_its_own_log_group():
    doc = template()
    function = doc["Resources"]["AgentFunction"]["Properties"]
    assert function["Role"] == {"Fn::GetAtt": ["AgentRole", "Arn"]}
    assert function["Runtime"] == "python3.12"
    assert function["LoggingConfig"]["LogGroup"] == {"Ref": "AgentLogGroup"}
    assert "Policies" not in function
    paths = {(e["Properties"]["Method"], e["Properties"]["Path"]) for e in function["Events"].values()}
    assert paths == {("GET", "/findings"), ("POST", "/runs"), ("POST", "/findings/{id}/decisions")}
    assert "Auth" not in (doc["Resources"]["AgentHttpApi"].get("Properties") or {})
    assert "AccessLogSettings" not in (doc["Resources"]["AgentHttpApi"].get("Properties") or {})


def test_model_id_default_matches_the_client_default():
    from ledgerpilot_agent.model import DEFAULT_BEDROCK_MODEL_ID

    params = template()["Parameters"]
    assert params["BedrockModelId"]["Default"] == DEFAULT_BEDROCK_MODEL_ID
    assert DEFAULT_BEDROCK_MODEL_ID.endswith(params["FoundationModelId"]["Default"])
    assert params["BudgetEmail"]["NoEcho"] is True and "Default" not in params["BudgetEmail"]


def test_function_environment_carries_the_guardrail_and_no_credentials():
    doc = template()
    variables = doc["Resources"]["AgentFunction"]["Properties"]["Environment"]["Variables"]
    assert set(variables) == {"BEDROCK_MODEL_ID", "BEDROCK_GUARDRAIL_ID", "BEDROCK_GUARDRAIL_VERSION", "FINDINGS_TABLE",
                              "RUNS_TABLE", "FINDINGS_LIST_INDEX", "LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING"}
    assert variables["BEDROCK_GUARDRAIL_ID"] == {"Fn::GetAtt": ["Guardrail", "GuardrailId"]}
    assert variables["LANGCHAIN_TRACING_V2"] == "false" and variables["LANGSMITH_TRACING"] == "false"
    guardrail = doc["Resources"]["Guardrail"]["Properties"]
    pii = {entry["Type"] for entry in guardrail["SensitiveInformationPolicyConfig"]["PiiEntitiesConfig"]}
    assert {"NAME", "EMAIL", "PHONE", "ADDRESS", "US_SOCIAL_SECURITY_NUMBER"} <= pii
    (topic,) = guardrail["TopicPolicyConfig"]["TopicsConfig"]
    assert (topic["Name"], topic["Type"]) == ("UnapprovedPosting", "DENY")
