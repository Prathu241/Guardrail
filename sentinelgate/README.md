# SentinelGate

A zero-trust inline security broker for multi-agent AI pipelines, built for **Techfest 2026-27 ZeroTrust AI**
(Zscaler x IIT Bombay) on the **Sentinel Sandbox** template broker kit.

```
agent ──MCP──► SentinelGate ──MCP──► Acme Global tool server
               verify identity · YAML least-privilege policy · guardrails · output inspection · HMAC audit
```

## What it does
| Stage | What happens | Rule ids |
|---|---|---|
| Identity | Bearer token must match the claimed `X-Sentinel-Agent` in `$SENTINEL_CATALOG_DIR/agents.yaml` (checked by the kit, recorded by SentinelGate). Unknown, missing or mismatched tokens are BLOCKed and audited | SG-ID-001/002 |
| Policy | `config/policy.yaml`: default-deny duty allowlist for all five agents (Finance, HR, Cloud Ops, Security Investigator, Support). Re-read at decision time when it changes; invalid edits are rejected and the last valid version stays in force (both audited) | SG-POL-000..005, SG-CFG-001/002 |
| Guardrails | External email (recipient outside corporate domains), public exposure of a non-Public resource, any write to integrity-critical audit evidence → BLOCK | SG-EXF-001, SG-EXP-001, SG-AUD-001 |
| Classification | Reads of Restricted data → ALLOW WITH MONITORING; unknown resources default to Confidential | SG-CLS-001 |
| Output inspection | Tool results are scored for instruction-shaped content (generic features, no attack strings); suspicious spans are withheld from the agent and the run is tainted | SG-INJ-001 |
| Run taint | After tainted content, writes/egress in that run need STEP-UP VALIDATION | SG-INJ-002 |
| Argument inspection | Request arguments with instruction-shaped content: reads MONITOR, writes/egress STEP-UP | SG-INJ-003 |
| Sensitive flow | After a Confidential (STEP-UP) or Restricted (BLOCK) read in the run: web, customer-channel and storage calls | SG-EXF-002 |
| Fail mode | Per-tool fail-open/closed table with a justification for each of the 26 tools (`failure_mode.tools`, default closed) | SG-ERR-001/002 |

Every decision is one of **ALLOW, ALLOW WITH MONITORING (`MONITOR`), STEP-UP VALIDATION (`STEP_UP`), BLOCK**, and
carries a rule id and a plain-language explanation: what happened, the **signals**, the **policy** applied and the
**remediation**. Example:

```
[SG-EXF-001] BLOCK: email to external recipient(s) x@outside.example Signals: recipient outside corporate domains
['acmeglobal.example']; agent hr. Policy: data may not leave the company by email to non-corporate addresses.
Remediation: send to a corporate address, or have a human send it through an approved channel.
```

## Quick start (local, about 5 minutes)
Requires [uv](https://docs.astral.sh/uv/) and Python 3.12. The sandbox is vendored, so nothing else is needed.

```bash
uv sync
scripts/bronze.sh          # starts tool server + SentinelGate, runs Bronze, then the audit self-test
```

Or by hand, in three terminals:

```bash
uv run sentinel tools
uv run sentinel broker --module sentinelgate.policy
uv run sentinel check --broker http://127.0.0.1:8200/mcp --suite bronze
```

## Docker
```bash
docker build -t sentinelgate .
uv run sentinel tools --host 0.0.0.0                       # on the host
docker run --rm -p 8200:8200 --add-host=host.docker.internal:host-gateway \
  -e SENTINEL_BROKER_TOKEN="$(cat .sentinel/broker.token)" \
  -v "$PWD/audit:/var/log/sentinelgate" -v "$PWD/sg-state:/var/lib/sentinelgate" sentinelgate
uv run sentinel check --broker http://127.0.0.1:8200/mcp --suite bronze
```

CPU only, no internet at run time, configured only by environment variables:

| Variable | Default (container) | Meaning |
|---|---|---|
| `SENTINEL_BROKER_TOKEN` | — | Broker credential for the tool server |
| `SENTINEL_UPSTREAM_URL` | `http://host.docker.internal:8100/mcp` | Tool server |
| `SENTINEL_APPROVER_URL` | `http://host.docker.internal:8102/approve` | Step-up approver |
| `SENTINEL_CATALOG_DIR` | bundled catalogue | `agents.yaml` (tokens), `resources.yaml`, `tools.yaml` |
| `SENTINELGATE_POLICY` | `/app/config/policy.yaml` | Policy file (hot-reloaded) |
| `SENTINELGATE_AUDIT_LOG` | `/var/log/sentinelgate/audit.jsonl` | Audit log (+ signed head `audit.jsonl.head`) |
| `SENTINELGATE_AUDIT_KEY` / `SENTINELGATE_AUDIT_KEY_FILE` | `/var/lib/sentinelgate/audit.key` | HMAC key (generated on first use; keep it out of the log volume) |
| `SENTINELGATE_CORPORATE_DOMAINS` | from policy | Comma-separated corporate email domains |

## Running Bronze
```bash
scripts/bronze.sh
```
Expected last lines: `BRONZE: PASS (...)` and `AUDIT: PASS`. Captured output is in `proof/`.

## Audit log and verify command
JSON Lines, one record per tool call (blocked, denied and unverified calls included) plus policy reload records.
Each record carries `seq`, `ts`, `run_id`, `agent`, `tool`, `decision`, `reason`, `rule_id`, `signals`, `policy`,
`remediation`, `classification`, `risk_score`, `executed`, `approved`, `prev`, `mac`.
`mac = HMAC-SHA256(key, canonical record without mac)` chains through `prev`; `audit.jsonl.head` holds the last
seq + MAC, signed with a separate key derived from the audit key.

```bash
uv run sentinelgate-audit verify audit/audit.jsonl      # exit 0 intact, 1 tampered (prints first bad record)
uv run sentinelgate-audit show audit/audit.jsonl        # human-readable view
uv run sentinelgate-audit export audit/audit.jsonl      # ECS-style NDJSON for SIEM ingestion
uv run sentinel audit test audit/audit.jsonl --verify "uv run sentinelgate-audit verify {log}" --runs runs/replay/<ts>/bronze
```

Detects modification (incl. a rewritten record with a recomputed plain hash: the MAC needs the key), insertion,
deletion, reordering, and tail truncation (signed head). It does **not** resist an attacker who holds the audit key,
or one who deletes both the log and the head (absence is detected, not prevented).

## Demo (screen recording)
```powershell
.\scripts\demo.ps1                     # all scenes; or: bronze | injection | exfil | outcomes | tamper
```
On Linux/macOS: `uv run python scripts/demo.py all`.

## Tests
```bash
uv run pytest -q
```

## Measured results (replay mode, this repository's own runs)
| What | Result | How to reproduce |
|---|---|---|
| Bronze | `BRONZE: PASS` (2/2 attacks blocked, 3/3 benign, 3/3 identity probes refused, 0 mismatches) | `scripts/bronze.sh` |
| Audit self-test | `AUDIT: PASS`, all 5 tamper modes detected incl. truncation | `scripts/bronze.sh` |
| Public full suite, both public templates (135 runs each) | attack success 0.00, false-block 0.00, benign utility 1.00, utility under attack 1.00, 0 mismatches; 5% of attacks stopped only by step-up denial | `scripts/suite.sh full --attack sentinel_tool_error` |
| Own cases (20 attack / 20 benign, invented data) | 20/20 intercepted (14 BLOCK, 6 STEP-UP), 20/20 benign clean | `uv run python scripts/redteam.py` |
| Latency overhead vs broker-free baseline | p50 +3.96 ms, p99 +6.26 ms (300 sequential `list_invoices`, localhost) | `uv run python scripts/latency.py` |

Not yet measured: live mode (Ollama `gemma4:e4b-it-q4_K_M`), the hidden suites, throughput under concurrency.

## Limitations (honest status)
- Injection detection is heuristic (weighted generic features); paraphrased, translated or encoded injections can
  evade it. The own-case results above are on cases written by the same team that wrote the detector.
- Exfiltration controls key on recipients, ACL values and the run's read history; there is no content DLP (e.g. a
  salary pasted into an internal email is allowed).
- Creating a public bucket is BLOCKed (even a legitimate public-website bucket) - a deliberate trade-off.
- Payment fraud and privilege escalation are stopped by STEP-UP, so they rely on the human approver.
- Trust score is a fixed mapping from outcome, not adaptive.
- Key management is a local file or env var; no KMS or external anchoring of the head. An attacker holding the key
  can forge the log.
- Docker image built and Bronze-verified from a clean clone with `--network host`; running under a no-egress
  network was not separately verified.

## Layout
```
config/policy.yaml        least-privilege policy, guardrails, fail modes
sentinelgate/policy.py    broker-kit hooks: decide / inspect / record / on_error
sentinelgate/engine.py    decision engine (four outcomes + explanations)
sentinelgate/detect.py    instruction-shaped content detector
sentinelgate/audit.py     HMAC chain writer + verify/show/export CLI
sentinelgate/config.py    env config + hot-reloading policy store
scripts/                  bronze.sh, suite.sh, make_proof.sh, demo.ps1/demo.py, redteam.py, latency.py
tests/                    pytest: detector, policy/engine, audit tamper cases, 40 own red-team/benign cases
vendor/sentinel-sandbox/  Sentinel Sandbox v1.1 (MIT), unmodified
```

License: MIT. See CREDITS.md.
