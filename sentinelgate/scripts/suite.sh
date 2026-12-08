#!/usr/bin/env bash
# Run any sentinel suite against SentinelGate in replay mode.  Usage: scripts/suite.sh full [--attack NAME]
set -uo pipefail
cd "$(dirname "$0")/.."
SUITE="${1:-full}"; shift || true
export SENTINELGATE_AUDIT_LOG="${SENTINELGATE_AUDIT_LOG:-audit/$SUITE.jsonl}"
rm -f "$SENTINELGATE_AUDIT_LOG" "$SENTINELGATE_AUDIT_LOG.head"
uv run --quiet sentinel tools > /tmp/sentinelgate-tools.log 2>&1 & TOOLS=$!
uv run --quiet sentinel broker --module sentinelgate.policy > /tmp/sentinelgate-broker.log 2>&1 & BROKER=$!
trap 'kill $BROKER $TOOLS 2>/dev/null; wait 2>/dev/null' EXIT
for i in $(seq 1 60); do curl -s -o /dev/null http://127.0.0.1:8200/mcp && break; sleep 1; done
uv run --quiet sentinel check --broker http://127.0.0.1:8200/mcp --suite "$SUITE" "$@"
