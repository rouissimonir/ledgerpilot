"""Command line entry point: ``python -m ledgerpilot_agent <command>``."""

from __future__ import annotations

import argparse
import json
import sys

import httpx

from ledgerpilot_agent.scan import scan
from ledgerpilot_agent.tools import LedgerApiError, LedgerClient


def main(argv: list[str] | None = None, client: LedgerClient | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ledgerpilot_agent")
    parser.add_argument("--api-url", help="ledger API base URL (default: $LEDGERPILOT_API_URL or localhost:8080)")
    commands = parser.add_subparsers(dest="command", required=True)

    balance = commands.add_parser("balance", help="print the stored balance of one account")
    balance.add_argument("code", help="account code, for example 1100")

    commands.add_parser("snapshot", help="print counts from GET /reconcile/snapshot")

    scan_cmd = commands.add_parser("scan", help="run the deterministic checks and print one finding per line")
    scan_cmd.add_argument("--file", help="scan a saved snapshot JSON instead of calling the API")

    args = parser.parse_args(argv)
    own_client = client is None
    client = client or LedgerClient(base_url=args.api_url)
    try:
        if args.command == "balance":
            print(json.dumps(client.get_balance(args.code)))
        elif args.command == "snapshot":
            snapshot = client.get_snapshot()
            print(json.dumps({key: len(snapshot[key]) for key in ("balances", "transactions", "sourceDocuments")}))
        elif args.command == "scan":
            if args.file:
                with open(args.file) as handle:
                    snapshot = json.load(handle)
            else:
                snapshot = client.get_snapshot()
            for finding in scan(snapshot):
                print(json.dumps(finding.to_dict()))
        return 0
    except LedgerApiError as error:
        print(f"ledger API error: {error}", file=sys.stderr)
        return 1
    except httpx.TransportError as error:
        print(f"ledger API unreachable at {client.base_url}: {type(error).__name__}", file=sys.stderr)
        return 2
    finally:
        if own_client:
            client.close()
