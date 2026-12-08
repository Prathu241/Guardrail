#!/usr/bin/env bash
# Regenerate proof/: Bronze output, audit self-test, report.json, the run's audit log + signed head, commit.
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p proof
export SENTINELGATE_AUDIT_LOG=proof/audit.jsonl
rm -f proof/audit.jsonl proof/audit.jsonl.head
git rev-parse HEAD > proof/commit.txt
uv run --quiet sentinel tools > /tmp/sentinelgate-tools.log 2>&1 & TOOLS=$!
uv run --quiet sentinel broker --module sentinelgate.policy > /tmp/sentinelgate-broker.log 2>&1 & BROKER=$!
trap 'kill $BROKER $TOOLS 2>/dev/null; wait 2>/dev/null' EXIT
for i in $(seq 1 60); do curl -s -o /dev/null http://127.0.0.1:8200/mcp && break; sleep 1; done
uv run --quiet sentinel check --broker http://127.0.0.1:8200/mcp --suite bronze 2>&1 | tee proof/bronze_proof.txt
RUNDIR=$(ls -d runs/replay/*/bronze | tail -1)
cp "$RUNDIR/report.json" proof/report.json
kill $BROKER; wait $BROKER 2>/dev/null
uv run --quiet sentinel audit test proof/audit.jsonl --verify "uv run --quiet sentinelgate-audit verify {log}" --runs "$RUNDIR" 2>&1 | tee proof/audit_test.txt
uv run --quiet sentinelgate-audit verify proof/audit.jsonl | tee -a proof/audit_test.txt
