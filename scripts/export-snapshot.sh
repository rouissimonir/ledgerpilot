#!/usr/bin/env bash
# Writes GET /reconcile/snapshot to agent/evals/fixtures/snapshot-v1.json, pretty-printed.
# Run after scripts/reset-ledger.sh so the fixture is the seeded ledger and nothing else.
set -euo pipefail

cd "$(dirname "$0")/.."

curl -fsS http://localhost:8080/reconcile/snapshot \
  | python3 -c 'import json, sys; print(json.dumps(json.load(sys.stdin), indent=2))' \
  > agent/evals/fixtures/snapshot-v1.json
echo "wrote agent/evals/fixtures/snapshot-v1.json"
