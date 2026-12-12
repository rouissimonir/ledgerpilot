import json
import logging
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import yaml

from ledgerpilot_agent.handler import handle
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


class FakeDynamo:
    def __init__(self, findings=None, page_size=None):
        self.tables = {
            "findings": FakeTable("findingId", findings, page_size),
            "runs": FakeTable("runId"),
        }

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


def test_runs_and_decisions_are_not_implemented_yet_and_echo_nothing():
    body = json.dumps({"description": "Invoice 1042", "memo": "m", "prompt": "p"})
    for path in ("/runs", "/findings/abc/decisions"):
        dynamo = FakeDynamo()
        response = handle(event("POST", path, body), store=store(dynamo))
        assert response["statusCode"] == 501
        assert json.loads(response["body"]) == {"error": "NOT_IMPLEMENTED"}
        for text in ("description", "memo", "prompt", "Invoice"):
            assert text not in response["body"]
        assert dynamo.tables["findings"].queries == []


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
