"""DynamoDB storage for cloud runs and findings. Amounts are written as Python ints and read back
as ints. boto3 is imported only when a store is built
from the environment, so importing this module needs nothing beyond the standard library."""

from __future__ import annotations

import os
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Protocol

# Every finding item carries this partition key so the ``listing`` index can Query them all.
LIST_PK = "FINDING"
LIST_INDEX = "listing"


class DecisionError(Exception):
    """404 when the finding does not exist, 409 when it is no longer PROPOSED."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


class FindingStore(Protocol):
    def put_run(self, item: dict[str, Any]) -> None: ...
    def put_finding(self, item: dict[str, Any]) -> None: ...
    def list_findings(self) -> list[dict[str, Any]]: ...
    def get_finding(self, finding_id: str) -> dict[str, Any] | None: ...
    def decide(self, finding_id: str, decision: str, actor: str, decided_at: str) -> dict[str, Any]: ...


def plain(value: Any) -> Any:
    """DynamoDB returns numbers as Decimal. Minor units are whole numbers, so they come back as int."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else str(value)
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [plain(item) for item in value]
    return value


class DynamoFindingStore:
    """Findings and runs in two tables. Listing is a Query on the ``listing`` index, never a Scan."""

    def __init__(self, dynamo: Any, findings_table: str, runs_table: str, list_index: str = LIST_INDEX) -> None:
        self._findings = dynamo.Table(findings_table)
        self._runs = dynamo.Table(runs_table)
        self._list_index = list_index

    def put_run(self, item: dict[str, Any]) -> None:
        self._runs.put_item(Item=item)

    def put_finding(self, item: dict[str, Any]) -> None:
        self._findings.put_item(Item={**item, "listPk": LIST_PK})

    def get_finding(self, finding_id: str) -> dict[str, Any] | None:
        item = self._findings.get_item(Key={"findingId": finding_id}).get("Item")
        return plain(item) if item is not None else None

    def decide(self, finding_id: str, decision: str, actor: str, decided_at: str) -> dict[str, Any]:
        """One conditional update: only a PROPOSED row changes. Cloud status stops at the decision;
        nothing here posts a journal or marks a row CORRECTED."""
        try:
            response = self._findings.update_item(
                Key={"findingId": finding_id},
                UpdateExpression="SET #s = :decision, #d = :decision, #a = :actor, #t = :decidedAt",
                ConditionExpression="attribute_exists(findingId) AND #s = :proposed",
                ExpressionAttributeNames={"#s": "status", "#d": "decision", "#a": "actor", "#t": "decidedAt"},
                ExpressionAttributeValues={
                    ":decision": decision,
                    ":actor": actor,
                    ":decidedAt": decided_at,
                    ":proposed": "PROPOSED",
                },
                ReturnValues="ALL_NEW",
            )
        except Exception as error:  # botocore ClientError; matched by code so botocore is not imported
            code = getattr(error, "response", {}).get("Error", {}).get("Code")
            if code != "ConditionalCheckFailedException":
                raise
            if self.get_finding(finding_id) is None:
                raise DecisionError(404, "FINDING_NOT_FOUND") from None
            raise DecisionError(409, "DECISION_CONFLICT") from None
        return plain(response["Attributes"])

    def list_findings(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        request: dict[str, Any] = {
            "IndexName": self._list_index,
            "KeyConditionExpression": "listPk = :pk",
            "ExpressionAttributeValues": {":pk": LIST_PK},
        }
        while True:
            page = self._findings.query(**request)
            items.extend(plain(item) for item in page.get("Items", []))
            last = page.get("LastEvaluatedKey")
            if not last:
                return items
            request["ExclusiveStartKey"] = last


def store_from_env(env: Mapping[str, str] | None = None, dynamo: Any | None = None) -> DynamoFindingStore:
    """The store the Lambda uses. Credentials are the function role; nothing is read from a profile."""
    env = os.environ if env is None else env
    if dynamo is None:
        import boto3  # provided by the Lambda runtime; optional locally (uv sync --group bedrock)

        dynamo = boto3.resource("dynamodb")
    return DynamoFindingStore(
        dynamo,
        env["FINDINGS_TABLE"],
        env["RUNS_TABLE"],
        env.get("FINDINGS_LIST_INDEX", LIST_INDEX),
    )
