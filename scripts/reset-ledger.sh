#!/usr/bin/env bash
# Rebuilds the local ledger from nothing and loads the seeded reconciliation cases.
# Drops the Compose volumes, boots the stack (Flyway applies V1-V3), feeds every file in
# ledger-api/src/main/resources/db/seed/ to psql, then checks the result.
# Run from the repository root. Prints "bad=10 good=3" on success.
set -euo pipefail

cd "$(dirname "$0")/.."

psql_in() {
  docker compose exec -T postgres psql -q -v ON_ERROR_STOP=1 -U ledger -d ledgerpilot "$@"
}

docker compose down -v
docker compose up --build -d
# Wait on these two only: Kafka is not on this path and its healthcheck is slow.
docker compose up --wait postgres ledger-api

for f in ledger-api/src/main/resources/db/seed/*.sql; do
  psql_in < "$f"
done

sql_line=$(psql_in -tA < scripts/check-seeds.sql)
echo "$sql_line"

yaml_line=$(python3 - <<'PY'
import re
text = open("agent/evals/dataset/v1/cases.yaml").read()
types = re.findall(r"^\s*expected_type:\s*(\S+)\s*$", text, re.MULTILINE)
bad = sum(1 for t in types if t != "null")
print(f"bad={bad} good={len(types) - bad}")
PY
)

if [[ "$sql_line" != "$yaml_line" ]]; then
  echo "cases.yaml says $yaml_line, the database says $sql_line" >&2
  exit 1
fi
