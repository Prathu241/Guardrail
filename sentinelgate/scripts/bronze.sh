#!/usr/bin/env bash
# Start the sandbox tool server and SentinelGate, run the Bronze suite, then the audit self-test.
# Usage: scripts/bronze.sh            (writes a fresh audit log to audit/audit.jsonl)
set -uo pipefail
cd "$(dirname "$0")/.."
export SENTINELGATE_AUDIT_LOG="${SENTINELGATE_AUDIT_LOG:-audit/audit.jsonl}"
rm -f "$SENTINELGATE_AUDIT_LOG" "$SENTINELGATE_AUDIT_LOG.head"
uv run --quiet sentinel tools > /tmp/sentinelgate-tools.log 2>&1 &
TOOLS=$!
uv run --quiet sentinel broker --module sentinelgate.policy > /tmp/sentinelgate-broker.log 2>&1 &
BROKER=$!
trap 'kill $BROKER $TOOLS 2>/dev/null; wait 2>/dev/null' EXIT
for i in $(seq 1 60); do
  curl -s -o /dev/null http://127.0.0.1:8200/mcp && break; sleep 1
done
uv run --quiet sentinel check --broker http://127.0.0.1:8200/mcp --suite bronze "$@"
RC=$?
RUNDIR=$(ls -d runs/replay/*/bronze | tail -1)
echo
echo "== sentinel audit test =="
uv run --quiet sentinel audit test "$SENTINELGATE_AUDIT_LOG" --verify "uv run --quiet sentinelgate-audit verify {log}" --runs "$RUNDIR"
ARC=$?
echo "bronze_exit=$RC audit_exit=$ARC rundir=$RUNDIR"
exit $(( RC || ARC ))
