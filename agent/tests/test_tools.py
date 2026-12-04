import json
from pathlib import Path

import httpx
import pytest

from ledgerpilot_agent.cli import main
from ledgerpilot_agent.tools import LedgerApiError, LedgerClient


def client_for(handler) -> tuple[LedgerClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = httpx.Client(transport=httpx.MockTransport(record))
    return LedgerClient(base_url="http://ledger.test/", http=http), seen


def test_get_balance_reads_the_account_route():
    client, seen = client_for(
        lambda r: httpx.Response(200, json={"accountCode": "1100", "debitMinor": 150000, "creditMinor": 0})
    )
    assert client.get_balance("1100") == {"accountCode": "1100", "debitMinor": 150000, "creditMinor": 0}
    assert [(r.method, r.url.path) for r in seen] == [("GET", "/accounts/1100/balance")]


def test_get_snapshot_reads_the_reconcile_route():
    snapshot = {"balances": [], "transactions": [], "sourceDocuments": []}
    client, seen = client_for(lambda r: httpx.Response(200, json=snapshot))
    assert client.get_snapshot() == snapshot
    assert seen[0].url.path == "/reconcile/snapshot"


def test_error_body_becomes_ledger_api_error():
    client, _ = client_for(
        lambda r: httpx.Response(404, json={"code": "NOT_FOUND", "message": "unknown account"})
    )
    with pytest.raises(LedgerApiError) as raised:
        client.get_balance("7777")
    assert raised.value.status_code == 404
    assert raised.value.code == "NOT_FOUND"


def test_base_url_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("LEDGERPILOT_API_URL", "http://from-env:9000/")
    assert LedgerClient(http=httpx.Client()).base_url == "http://from-env:9000"


def test_balance_command_prints_one_json_line(capsys):
    client, _ = client_for(
        lambda r: httpx.Response(200, json={"accountCode": "4000", "debitMinor": 0, "creditMinor": 150000})
    )
    assert main(["balance", "4000"], client=client) == 0
    assert json.loads(capsys.readouterr().out) == {"accountCode": "4000", "debitMinor": 0, "creditMinor": 150000}


def test_balance_command_exits_1_on_unknown_account(capsys):
    client, _ = client_for(
        lambda r: httpx.Response(404, json={"code": "NOT_FOUND", "message": "unknown account"})
    )
    assert main(["balance", "7777"], client=client) == 1
    assert "NOT_FOUND" in capsys.readouterr().err


def test_snapshot_command_prints_counts(capsys):
    snapshot = {
        "balances": [{"accountCode": "1000", "debitMinor": 0, "creditMinor": 0}],
        "transactions": [],
        "sourceDocuments": [],
    }
    client, _ = client_for(lambda r: httpx.Response(200, json=snapshot))
    assert main(["snapshot"], client=client) == 0
    assert json.loads(capsys.readouterr().out) == {"balances": 1, "transactions": 0, "sourceDocuments": 0}


def test_scan_command_prints_one_finding_per_line(capsys):
    fixture = Path(__file__).resolve().parents[1] / "evals" / "fixtures" / "snapshot-v1.json"
    client, seen = client_for(lambda r: httpx.Response(500))
    assert main(["scan", "--file", str(fixture)], client=client) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["type"] for line in lines][:2] == ["BALANCE_DRIFT", "UNBALANCED_JOURNAL"]
    assert len(lines) == 10
    assert seen == []
