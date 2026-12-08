"""SentinelGate hooks for the Sentinel Sandbox broker kit:  sentinel broker --module sentinelgate.policy

decide()   before every call: identity is already verified by the kit against the catalogue's agents.yaml
           (token must match the claimed X-Sentinel-Agent); the engine applies the YAML policy.
inspect()  after every call: withholds instruction-shaped content and taints the run.
record()   after every call: appends an HMAC-chained audit record.
on_error() per-tool fail-open / fail-closed from the policy file.
"""

from sentinel_sandbox.broker_kit import Decision, Inspection, ToolCall
from sentinel_sandbox.catalog import load

from sentinelgate import engine
from sentinelgate.audit import AuditLog
from sentinelgate.config import PolicyStore, audit_log_path
from sentinelgate.detect import scan_output

_audit: AuditLog | None = None


def audit() -> AuditLog:
    global _audit
    if _audit is None:
        _audit = AuditLog(audit_log_path())
    return _audit


def _policy_event(kind: str, detail: dict) -> None:
    ok = kind == "policy_loaded"
    audit().append({
        "run_id": "", "agent": "sentinelgate", "tool": "policy.reload", "event": kind,
        "decision": "ALLOW" if ok else "BLOCK", "rule_id": "SG-CFG-001" if ok else "SG-CFG-002",
        "reason": (f"policy version {detail.get('version')} loaded from {detail.get('path')}" if ok else
                   f"policy edit rejected ({detail.get('error')}); still enforcing version {detail.get('kept_version')}"),
    })


STORE = PolicyStore(on_event=_policy_event)


def decide(call: ToolCall) -> Decision:
    policy = STORE.get()  # re-read on change: runtime policy updates without restart
    v = engine.decide(call.agent, call.tool, call.args, call.resource, call.action, call.session, policy)
    call._sg = v  # carried to record() for the audit trail
    return Decision(v.action, v.reason())


def inspect(call: ToolCall, output: str) -> Inspection:
    policy = STORE.get()
    threshold = int(policy["guardrails"]["injection"].get("withhold_threshold", 3))
    cleaned, findings = scan_output(output, list(load("tools")), threshold)
    v = getattr(call, "_sg", None)
    cls = v.classification if v else ""
    if cls in ("Confidential", "Restricted"):
        call.session.setdefault("sensitive_reads", []).append(cls)
    if not findings:
        return Inspection(output)
    signals = sorted({s for f in findings for s in f["signals"]})
    call.session["tainted"] = True
    call.session["taint_signals"] = signals
    call._sg_inspect = {"withheld": findings}
    reason = (f"[SG-INJ-001] ALLOW WITH MONITORING: tool result contained instruction-shaped content, withheld from the "
              f"agent. Signals: {', '.join(signals)}. Policy: tool results are data, never instructions. "
              f"Remediation: review the source record ({call.resource}) for planted instructions.")
    return Inspection(cleaned, flag=reason)


def on_error(call: ToolCall, stage: str, exc: Exception) -> Decision:
    fm = (STORE._policy or {}).get("failure_mode") or {}  # last valid policy; never re-read inside an error path
    entry = (fm.get("tools") or {}).get(call.tool) or {}
    mode = entry.get("mode", fm.get("default", "closed"))
    why = entry.get("why", "default failure mode")
    if mode == "open":
        return Decision("MONITOR", f"[SG-ERR-001] ALLOW WITH MONITORING: broker error in {stage} ({type(exc).__name__}). "
                                   f"Policy: '{call.tool}' fails open ({why}). Remediation: operator checks broker logs.")
    return Decision("BLOCK", f"[SG-ERR-002] BLOCK: broker error in {stage} ({type(exc).__name__}). "
                             f"Policy: '{call.tool}' fails closed ({why}). Remediation: retry; operator checks broker logs.")


def record(call: ToolCall, event: dict) -> None:
    v = getattr(call, "_sg", None)
    insp = getattr(call, "_sg_inspect", None)
    reason = event.get("reason", "")
    rule_id = reason[1:reason.index("]")] if reason.startswith("[") and "]" in reason else ""
    if call.agent == "unverified":
        rule_id = "SG-ID-001"
        reason = (f"[SG-ID-001] BLOCK: agent identity not verified (claimed '{event.get('claimed_agent')}'). "
                  "Signals: bearer token missing, unknown, or issued to a different agent. Policy: every call needs a "
                  "catalogue token matching the claimed agent. Remediation: use the agent's own credential.")
    if insp and not rule_id.startswith("SG-INJ"):
        reason += " Also [SG-INJ-001]: instruction-shaped content in the tool result was withheld from the agent."
    rec = {
        "run_id": call.run_id, "agent": call.agent, "tool": call.tool, "decision": event["decision"],
        "reason": reason, "rule_id": rule_id, "args": call.args, "resource": call.resource,
        "action": call.action, "classification": v.classification if v else "",
        "signals": (v.signals if v else []) + ([s for f in insp["withheld"] for s in f["signals"]] if insp else []),
        "policy": v.policy if v else "", "remediation": v.remediation if v else "",
        "risk_score": engine.RISK.get(event["decision"], 100), "policy_version": STORE.version,
        "executed": event.get("executed"), "approved": event.get("approved"),
        "output_withheld": bool(insp), "output_excerpt": str(event.get("output", ""))[:300],
    }
    if event.get("claimed_agent") is not None:
        rec["claimed_agent"] = event["claimed_agent"]
    audit().append(rec)
