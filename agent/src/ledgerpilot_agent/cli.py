"""Command line entry point: ``python -m ledgerpilot_agent <command>``."""

from __future__ import annotations

import argparse
import json
import sys

import httpx

from ledgerpilot_agent.explain import explain_finding
from ledgerpilot_agent.model import RationaleModel, model_from_env
from ledgerpilot_agent.report import live_report
from ledgerpilot_agent.scan import scan
from ledgerpilot_agent.tools import LedgerApiError, LedgerClient


def main(
    argv: list[str] | None = None,
    client: LedgerClient | None = None,
    model: RationaleModel | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="ledgerpilot_agent")
    parser.add_argument("--api-url", help="ledger API base URL (default: $LEDGERPILOT_API_URL or localhost:8080)")
    commands = parser.add_subparsers(dest="command", required=True)

    balance = commands.add_parser("balance", help="print the stored balance of one account")
    balance.add_argument("code", help="account code, for example 1100")

    commands.add_parser("snapshot", help="print counts from GET /reconcile/snapshot")

    scan_cmd = commands.add_parser("scan", help="run the deterministic checks and print one finding per line")
    scan_cmd.add_argument("--file", help="scan a saved snapshot JSON instead of calling the API")

    explain_cmd = commands.add_parser("explain", help="explain one finding through the configured model key")
    explain_cmd.add_argument("--type", required=True, dest="finding_type", help="finding type, for example MISSING_ENTRY")
    explain_cmd.add_argument("--file", help="scan a saved snapshot JSON instead of calling the API")

    live = commands.add_parser("live", help="explain the ten seeded bugs through the configured model and write a report")
    live.add_argument("--file", required=True, help="saved snapshot JSON to scan")
    live.add_argument("--cases", default="evals/dataset/v1/cases.yaml", help="seeded cases (default: %(default)s)")
    live.add_argument("--report", default="evals/last-report.json", help="report file to write (default: %(default)s)")

    run = commands.add_parser("run", help="scan, propose every finding, and stop before apply")
    run.add_argument("--thread", required=True, help="thread id to resume later")
    run.add_argument("--db", default="ledgerpilot-runs.sqlite", help="checkpoint file (default: %(default)s)")

    resume = commands.add_parser("resume", help="apply approved findings on a stopped thread")
    resume.add_argument("--thread", required=True)
    resume.add_argument("--db", default="ledgerpilot-runs.sqlite")

    decide = commands.add_parser("decide", help="record a decision on a finding, as the named person")
    decide.add_argument("finding_id")
    decide.add_argument("decision", choices=["APPROVED", "REJECTED"])
    decide.add_argument("--actor", required=True)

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
            for finding in scan(_load_snapshot(client, args.file)):
                print(json.dumps(finding.to_dict()))
        elif args.command == "explain":
            return _explain(client, args, model)
        elif args.command == "live":
            return _live(client, args, model)
        elif args.command == "decide":
            print(json.dumps(client.decide(args.finding_id, args.decision, args.actor)))
        elif args.command in ("run", "resume"):
            return _run_graph(client, args)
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


def _load_snapshot(client: LedgerClient, path: str | None) -> dict:
    if path:
        with open(path) as handle:
            return json.load(handle)
    return client.get_snapshot()


def _explain(client: LedgerClient, args: argparse.Namespace, model: RationaleModel | None) -> int:
    matches = [f.to_dict() for f in scan(_load_snapshot(client, args.file)) if f.type == args.finding_type]
    if not matches:
        print(f"no {args.finding_type} finding in the snapshot", file=sys.stderr)
        return 1
    finding = matches[0]
    model = model if model is not None else model_from_env()
    if model is None:
        print("no model key set; using template", file=sys.stderr)
    explanation = explain_finding(finding, model)
    if explanation.error:
        print(f"model call failed; using template ({explanation.error})", file=sys.stderr)
    print(json.dumps({key: finding[key] for key in ("type", "accountCodes", "amountMinor", "currency")}
                     | {"rationale": explanation.text, "source": explanation.source}))
    return 0


def _live(client: LedgerClient, args: argparse.Namespace, model: RationaleModel | None = None) -> int:
    # Imported here so the other commands do not need PyYAML.
    import yaml

    model = model if model is not None else model_from_env()
    if model is None:
        print("BEDROCK_MODEL_ID is not set", file=sys.stderr)
        return 2
    with open(args.cases) as handle:
        cases = yaml.safe_load(handle)
    report = live_report(_load_snapshot(client, args.file), cases, model)
    with open(args.report, "w") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")
    faith = report["explanationFaithfulness"]
    print(
        f"modelId={report['modelId']} scannerRecall={report['scannerRecall']:.2f} "
        f"cleanFalseFindings={report['cleanFalseFindings']} "
        f"faithful={faith['passed']}/{faith['total']} guardrailPass={report['guardrailPass']:.2f}"
    )
    return 0


def _run_graph(client: LedgerClient, args: argparse.Namespace) -> int:
    # Imported here so the read-only commands start without loading the graph runtime.
    from langgraph.checkpoint.sqlite import SqliteSaver

    from ledgerpilot_agent.graph import build_graph

    config = {"configurable": {"thread_id": args.thread}}
    with SqliteSaver.from_conn_string(args.db) as saver:
        graph = build_graph(client, saver)
        if args.command == "run":
            state = graph.invoke({}, config)
            for finding_id, finding in zip(state["proposed"], state["findings"], strict=True):
                print(json.dumps({"findingId": finding_id, "type": finding["type"],
                                  "accountCodes": finding["accountCodes"], "amountMinor": finding["amountMinor"],
                                  "currency": finding["currency"]}))
            print(f"stopped before apply; record decisions, then resume --thread {args.thread}", file=sys.stderr)
            return 0
        if graph.get_state(config).next != ("apply",):
            print(f"thread {args.thread} is not waiting at apply", file=sys.stderr)
            return 1
        state = graph.invoke(None, config)
        for row in state["applied"]:
            print(json.dumps(row))
        print(json.dumps(state["summary"]))
        return 0
