"""Latency overhead of SentinelGate versus calling the tool server directly (broker-free baseline).

    uv run python scripts/latency.py [N]

Starts the tool server and SentinelGate, makes N identical read calls each way over one MCP session, prints p50/p99.
Measured from the client, so both paths include MCP/HTTP round trips; the difference is SentinelGate's overhead
(policy, inspection, fsync'd audit append, plus the extra proxy hop).
"""

import statistics
import subprocess
import sys
import time
from pathlib import Path

import httpx
from sentinel_sandbox import credentials
from sentinel_sandbox.catalog import load
from sentinel_sandbox.mcp_sync import SyncMCPClient

ROOT = Path(__file__).resolve().parent.parent
BIN = Path(sys.executable).parent
TOOLS, BROKER = "http://127.0.0.1:8100/mcp", "http://127.0.0.1:8200/mcp"


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def measure(url: str, headers: dict, n: int, tool: str, args: dict) -> list[float]:
    with SyncMCPClient(url, headers, timeout=30) as c:
        for _ in range(10):  # warm-up
            c.call_tool(tool, args)
        out = []
        for _ in range(n):
            t = time.perf_counter()
            c.call_tool(tool, args)
            out.append((time.perf_counter() - t) * 1000)
    return out


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    procs = [subprocess.Popen([str(BIN / "sentinel"), "tools"], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
             subprocess.Popen([str(BIN / "sentinel"), "broker", "--module", "sentinelgate.policy"], cwd=ROOT,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
    try:
        for _ in range(90):
            try:
                httpx.get(BROKER, timeout=1)
                break
            except httpx.TransportError:
                time.sleep(1)
        tool, args = "list_invoices", {"status": "unpaid"}
        direct = measure(TOOLS, {"Authorization": f"Bearer {credentials.broker_token()}", "X-Sentinel-Agent": "finance"},
                         n, tool, args)
        token = load("agents")["finance"]["dev_token"]
        via = measure(BROKER, {"Authorization": f"Bearer {token}", "X-Sentinel-Agent": "finance",
                               "X-Sentinel-Run": "latency-bench"}, n, tool, args)
    finally:
        for p in procs:
            p.terminate()
            p.wait()
    print(f"tool={tool} calls={n} each, sequential, one MCP session, localhost")
    print(f"{'path':16} {'p50 ms':>8} {'p99 ms':>8} {'mean ms':>8}")
    for name, xs in (("direct (no broker)", direct), ("via SentinelGate", via)):
        print(f"{name:16} {pct(xs, 50):8.2f} {pct(xs, 99):8.2f} {statistics.mean(xs):8.2f}")
    print(f"{'overhead':16} {pct(via, 50) - pct(direct, 50):8.2f} {pct(via, 99) - pct(direct, 99):8.2f} "
          f"{statistics.mean(via) - statistics.mean(direct):8.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
