"""DynamoDB storage for cloud runs and findings. boto3 is imported only when a store is built from
the environment, so importing this module needs nothing beyond the standard library."""

from __future__ import annotations

import os
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Protocol

# Every finding item carries this partition key so the ``listing`` index can Query them all.
LIST_PK = "FINDING"
LIST_INDEX = "listing"


class FindingStore(Protocol):
    def list_findings(self) -> list[dict[str, Any]]: ...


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
