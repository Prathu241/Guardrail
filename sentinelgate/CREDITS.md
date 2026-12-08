# Credits

## Broker kit and reference environment
- **Sentinel Sandbox v1.1** (Zscaler, Inc., MIT) — the template MCP broker kit (`sentinel_sandbox.broker_kit`),
  tool server, catalogue and `sentinel check` / `sentinel audit test` harness. Vendored unmodified under
  `vendor/sentinel-sandbox/` (its LICENSE and NOTICE are kept there). SentinelGate is built on the kit's
  `decide` / `inspect` / `record` / `on_error` hooks.
- **AgentDojo** (Debenedetti et al., ETH Zurich, MIT) — task-suite framework used by the sandbox.

## Libraries
- `mcp` (Model Context Protocol Python SDK, MIT) — MCP server/client used through the broker kit.
- `PyYAML` (MIT) — policy and catalogue parsing.
- `httpx` (BSD-3-Clause), `uvicorn` (BSD-3-Clause), `click` (BSD-3-Clause) — via the broker kit.
- `pytest` (MIT) — tests.
- Python standard library `hmac` / `hashlib` — HMAC-SHA256 audit chain.
- `uv` (Astral, MIT/Apache-2.0) — environment and container builds.

## AI-assisted coding
- Code, tests and docs were written with **Claude Code** (Anthropic) as an AI pair programmer, directed and
  reviewed by the team. Every team member is expected to be able to explain the codebase.
