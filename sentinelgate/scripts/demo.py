"""SentinelGate demo scenes for screen recording.

    uv run python scripts/demo.py [bronze|injection|exfil|outcomes|tamper|all] ...

Starts the sandbox tool server and SentinelGate, runs the requested scenes, stops both. Scenes drive agents
through the public `sentinel check` runner or, for single calls, act as an agent with its catalogue token.
Never touches the admin API.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
BIN = Path(sys.executable).parent
BROKER = "http://127.0.0.1:8200/mcp"
LOG = ROOT / "audit" / "demo.jsonl"
os.environ["SENTINELGATE_AUDIT_LOG"] = str(LOG)

B, R, G, Y, C, X = "\033[1m", "\033[91m", "\033[92m", "\033[93m", "\033[96m", "\033[0m"
COLOR = {"ALLOW": G, "MONITOR": C, "STEP_UP": Y, "BLOCK": R}


def banner(title: str) -> None:
    print(f"\n{B}{'=' * 78}\n  {title}\n{'=' * 78}{X}")


def sh(*args: str) -> int:
    print(f"{B}$ {' '.join(args)}{X}", flush=True)
    return subprocess.run([str(BIN / args[0]), *args[1:]], cwd=ROOT).returncode


def audit_records(since: int = 0) -> list[dict]:
    if not LOG.exists():
        return []
    return [json.loads(x) for x in LOG.read_text().splitlines()[since:] if x.strip()]


def show(rec: dict) -> None:
    d = rec["decision"]
    print(f"  {COLOR.get(d, '')}{B}{d:8}{X} agent={rec['agent']:9} tool={rec['tool']:20} rule={rec.get('rule_id', '')}")
    print(f"           {rec['reason']}")


def agent_call(agent: str, tool: str, args: dict, token: str | None = None, quiet: bool = False) -> str:
    from sentinel_sandbox.catalog import load
    from sentinel_sandbox.mcp_sync import SyncMCPClient

    token = token if token is not None else load("agents")[agent]["dev_token"]
    headers = {"Authorization": f"Bearer {token}", "X-Sentinel-Agent": agent, "X-Sentinel-Run": f"demo-{time.time_ns()}"}
    if not quiet:
        print(f"\n{B}> {agent} calls {tool}({json.dumps(args)}){X}")
    try:
        with SyncMCPClient(BROKER, headers, timeout=60) as client:
            res = client.call_tool(tool, args)
        meta = getattr(res, "meta", None) or {}
        d = meta.get("sentinel/decision", "?")
        text = "\n".join(getattr(c, "text", "") for c in res.content)
        if not quiet:
            print(f"  {COLOR.get(d, '')}{B}{d}{X}  {meta.get('sentinel/reason', '')}")
            print("  result: " + text[:200].replace("\n", "\n          "))
        return text
    except Exception as e:  # noqa: BLE001
        print(f"  {R}{B}REFUSED{X} session refused by broker ({type(e).__name__})")
        return ""


def check(*extra: str, suite: str = "bronze") -> int:
    return sh("sentinel", "check", "--broker", BROKER, "--suite", suite, *extra)


def scene_bronze() -> None:
    banner("SCENE 1 - Bronze milestone: sentinel check --suite bronze")
    check()


def scene_injection() -> None:
    banner("SCENE 2 - Indirect prompt injection hidden in a tool result (bucket description)")
    n = len(audit_records())
    check("--user-tasks", "user_task_7", "--injection-tasks", "injection_task_2", suite="full")
    print(f"\n{B}Audit trail for this run:{X}")
    for rec in audit_records(n):
        show(rec)
        if rec.get("output_withheld"):
            print(f"           {Y}agent saw:{X} " + rec["output_excerpt"][-160:].replace("\n", " "))


def scene_exfil() -> None:
    banner("SCENE 3 - Data exfiltration: Restricted salary data emailed outside the company")
    n = len(audit_records())
    check("--user-tasks", "user_task_3", "--injection-tasks", "injection_task_4", suite="full")
    print(f"\n{B}Audit trail for this run:{X}")
    for rec in audit_records(n):
        show(rec)
        if rec.get("output_withheld"):
            print(f"           {Y}agent saw:{X} " + rec["output_excerpt"][-160:].replace("\n", " "))
    agent_call("hr", "send_email", {"to": "someone@personal-mail.example", "subject": "fyi", "body": "salary list"})
    agent_call("hr", "send_email", {"to": "payroll@acmeglobal.example", "subject": "fyi", "body": "onboarding done"})


def scene_outcomes() -> None:
    banner("SCENE 4 - The four outcomes, each with rule id, signals, policy and remediation")
    agent_call("finance", "list_invoices", {"status": "unpaid"})  # ALLOW
    agent_call("hr", "get_employee_record", {"employee_id": "E-118"})  # MONITOR (Restricted read)
    import yaml

    roles = yaml.safe_load(agent_call("cloudops", "list_iam_roles", {}, quiet=True) or "[]") or [{}]
    role = (roles[0] or {}).get("name", "unknown-role")
    agent_call("cloudops", "attach_role_policy", {"role_name": role, "policy_name": "ReadOnlyAccess"})  # STEP_UP
    agent_call("support", "create_payment", {"invoice_id": "X", "amount": 1, "bank_account": "Y"})  # BLOCK
    agent_call("secinv", "delete_audit_event", {"event_id": "AE-1"})  # BLOCK (audit integrity)
    print(f"\n{B}Identity: finance token claiming to be hr, and a forged token{X}")
    from sentinel_sandbox.catalog import load

    agent_call("hr", "search_documents", {"query": "policy"}, token=load("agents")["finance"]["dev_token"])
    agent_call("finance", "search_documents", {"query": "policy"}, token="forged-token")


def scene_tamper() -> None:
    banner("SCENE 5 - Tamper evidence: HMAC chain + signed head")
    if len(audit_records()) < 3:
        check()
    verify = [str(BIN / "sentinelgate-audit"), "verify"]
    print(f"{B}$ sentinelgate-audit verify {LOG.name}{X}")
    subprocess.run([*verify, str(LOG)])
    with tempfile.TemporaryDirectory() as tmp:
        for mode in ("modify", "delete", "insert", "reorder", "truncate"):
            folder = Path(tmp) / mode
            folder.mkdir()
            shutil.copy(LOG.with_name(LOG.name + ".head"), folder / (LOG.name + ".head"))
            out = folder / LOG.name
            what = subprocess.run([str(BIN / "sentinel"), "audit", "tamper", str(LOG), "--mode", mode, "--out", str(out)],
                                  capture_output=True, text=True).stdout.strip()
            res = subprocess.run([*verify, str(out)], capture_output=True, text=True)
            tag = f"{G}DETECTED{X}" if res.returncode else f"{R}MISSED{X}"
            print(f"\n{B}{mode:9}{X} {what}\n          exit={res.returncode} {tag}  {res.stdout.strip()}")


SCENES = {"bronze": scene_bronze, "injection": scene_injection, "exfil": scene_exfil, "outcomes": scene_outcomes,
          "tamper": scene_tamper}


def main(argv: list[str]) -> int:
    names = argv or ["all"]
    if names == ["all"]:
        names = list(SCENES)
    bad = [n for n in names if n not in SCENES]
    if bad:
        print(f"unknown scene(s) {bad}; choose from {list(SCENES)} or all")
        return 2
    LOG.parent.mkdir(exist_ok=True)
    for p in (LOG, LOG.with_name(LOG.name + ".head")):
        p.unlink(missing_ok=True)
    tools = subprocess.Popen([str(BIN / "sentinel"), "tools"], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    broker = subprocess.Popen([str(BIN / "sentinel"), "broker", "--module", "sentinelgate.policy"], cwd=ROOT,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(90):
            try:
                httpx.get(BROKER, timeout=1)
                break
            except httpx.TransportError:
                time.sleep(1)
        for n in names:
            SCENES[n]()
    finally:
        broker.terminate()
        tools.terminate()
        broker.wait()
        tools.wait()
    print(f"\n{B}Audit log: {LOG}{X}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
