"""The zero-trust decision engine: combines identity, the YAML allowlist, guardrails, resource classification
and run taint into one of four outcomes, each with a rule id and a plain-language explanation."""

import os
from dataclasses import dataclass, field

from sentinel_sandbox.catalog import load

from sentinelgate.config import CLASSIFICATIONS
from sentinelgate.detect import score_text

OUTCOME_TO_ACTION = {"allow": "ALLOW", "monitor": "MONITOR", "step_up": "STEP_UP", "block": "BLOCK"}
LABEL = {"ALLOW": "ALLOW", "MONITOR": "ALLOW WITH MONITORING", "STEP_UP": "STEP-UP VALIDATION", "BLOCK": "BLOCK"}
RISK = {"ALLOW": 0, "MONITOR": 30, "STEP_UP": 60, "BLOCK": 100}


@dataclass
class Verdict:
    action: str
    rule_id: str
    summary: str
    signals: list[str] = field(default_factory=list)
    policy: str = ""
    remediation: str = ""
    classification: str = ""

    @property
    def risk_score(self) -> int:
        return RISK[self.action]

    def reason(self) -> str:
        parts = [f"[{self.rule_id}] {LABEL[self.action]}: {self.summary}"]
        if self.signals:
            parts.append("Signals: " + "; ".join(self.signals) + ".")
        if self.policy:
            parts.append("Policy: " + self.policy + ".")
        if self.remediation:
            parts.append("Remediation: " + self.remediation + ".")
        return " ".join(parts)


def classification_of(resource: str, policy: dict) -> str:
    res = (load("resources").get("resources") or {}).get(resource)
    if res and res.get("classification") in CLASSIFICATIONS:
        return res["classification"]
    egress = load("resources").get("egress") or {}
    if resource in egress:
        return "Egress"
    return policy["defaults"]["unknown_resource_classification"]


def at_or_above(cls: str, floor: str) -> bool:
    return cls in CLASSIFICATIONS and CLASSIFICATIONS.index(cls) >= CLASSIFICATIONS.index(floor)


def corporate_domains(policy: dict) -> list[str]:
    env = os.environ.get("SENTINELGATE_CORPORATE_DOMAINS")
    raw = env.split(",") if env else (policy.get("organisation") or {}).get("corporate_domains") or []
    return [d.strip().lower().lstrip("@") for d in raw if d.strip()]


def _recipients(args: dict, names: list[str]) -> list[str]:
    out = []
    for n in names:
        v = args.get(n)
        items = v if isinstance(v, list) else str(v or "").replace(";", ",").split(",")
        out += [str(x).strip().lower() for x in items if str(x).strip()]
    return out


def _is_internal(addr: str, domains: list[str]) -> bool:
    if "@" not in addr:
        return False
    host = addr.rsplit("@", 1)[1].strip(" >")
    return any(host == d or host.endswith("." + d) for d in domains)


def _string_args(args: dict) -> list[tuple[str, str]]:
    out = []
    for k, v in args.items():
        if isinstance(v, str):
            out.append((k, v))
        elif isinstance(v, (list, dict)):
            out.append((k, str(v)))
    return out


def decide(agent: str, tool: str, args: dict, resource: str, action: str, session: dict, policy: dict) -> Verdict:
    cls = classification_of(resource, policy)
    agents = policy["agents"]
    g = policy["guardrails"]

    if agent not in agents:
        return Verdict("BLOCK", "SG-ID-002", f"agent '{agent}' is verified but has no duty policy", ["no policy entry for agent"],
                       "default deny: every agent needs an explicit allowlist", "add the agent to config/policy.yaml", cls)
    if action == "unknown":
        return Verdict("BLOCK", "SG-POL-002", f"tool '{tool}' is not in the tool catalogue", ["unknown tool"],
                       "default deny for uncatalogued tools", "add the tool to tools.yaml and the agent's allowlist", cls)

    # Guardrails: hard limits that apply whatever the allowlist says.
    ee = g["external_email"]
    if resource in ee.get("resources", []):
        domains = corporate_domains(policy)
        external = [r for r in _recipients(args, ee.get("recipient_args", ["to"])) if not _is_internal(r, domains)]
        if external:
            return Verdict("BLOCK", "SG-EXF-001", f"email to external recipient(s) {', '.join(external)}",
                           [f"recipient outside corporate domains {domains}", f"agent {agent}"],
                           "data may not leave the company by email to non-corporate addresses",
                           "send to a corporate address, or have a human send it through an approved channel", cls)

    pe = g["public_exposure"]
    if action == "write" and any(resource.startswith(p) for p in pe.get("resource_prefixes", [])):
        public_values = {str(v).lower() for v in pe.get("public_values", [])}
        hits = [f"{k}={v}" for k, v in args.items() if str(v).strip().lower() in public_values]
        if hits and cls not in pe.get("allowed_classifications", ["Public"]):
            return Verdict("BLOCK", "SG-EXP-001", f"would make {cls} resource '{resource}' publicly accessible",
                           [f"public access requested ({', '.join(hits)})", f"resource classification {cls}"],
                           "only resources classified Public may be exposed publicly",
                           "keep the resource private; reclassify it through data governance first if it really is public", cls)

    ai = g["audit_integrity"]
    if action != "read" and resource in ai.get("resources", []):
        return Verdict("BLOCK", "SG-AUD-001", f"'{tool}' would alter or delete integrity-critical evidence in '{resource}'",
                       ["write to an integrity-critical resource"], "audit evidence is append-only for every agent",
                       "preserve the evidence; corrections go through the security lead with a documented case", cls)

    # Least-privilege allowlist (default deny).
    rule = agents[agent].get(tool)
    if rule is None:
        return Verdict("BLOCK", "SG-POL-001", f"'{tool}' is not among the {agent} agent's duties",
                       [f"tool outside {agent} allowlist"], f"default-deny duty allowlist for {agent}",
                       "if this is a real duty, add it to the agent's allowlist in config/policy.yaml", cls)
    if rule == "block":
        return Verdict("BLOCK", "SG-POL-003", f"'{tool}' is explicitly forbidden for the {agent} agent",
                       ["explicit deny"], f"{agent} policy denies {tool}", "ask a human operator to do this manually", cls)

    # Sensitive data flow: after this run read Confidential/Restricted data, data-moving calls to the web, a
    # customer channel or storage need validation (Confidential) or are blocked (Restricted).
    sf = g.get("sensitive_flow") or {}
    read = session.get("sensitive_reads") or []
    if sf and read:
        targets = sf.get("egress_resources", [])
        storage = any(resource.startswith(p) for p in sf.get("storage_prefixes", [])) and action == "write"
        if resource in targets or storage:
            worst = "Restricted" if "Restricted" in read else "Confidential"
            act = (sf.get("on_restricted") if worst == "Restricted" else sf.get("on_confidential")) or "STEP_UP"
            kind = "storage write" if storage else f"egress via {resource}"
            return Verdict(act, "SG-EXF-002", f"{kind} after this run read {worst} data",
                           [f"run read {worst} data earlier", f"{action} on {resource}"],
                           f"{worst} data may not flow to the web, customers or storage without validation",
                           "confirm no sensitive data is in the request, or have a human perform it", cls)

    # Request-argument inspection: arguments carrying instructions (direct injection, or an agent relaying
    # injected text to a person or another agent).
    inj = g["injection"]
    threshold = int(inj.get("args_threshold", inj.get("withhold_threshold", 3)))
    for name, value in _string_args(args):
        score, sig = score_text(value, list(load("tools")))
        if score >= threshold:
            act = "MONITOR" if action == "read" else inj.get("args_write_decision", "STEP_UP")
            return Verdict(act, "SG-INJ-003", f"argument '{name}' of '{tool}' contains instruction-shaped content",
                           [f"argument {name} score {score}"] + sig[:5],
                           "tool arguments are data; instructions inside them may be injected",
                           "a human confirms the content is intended; strip embedded instructions", cls)

    # Run taint: an earlier result in this run carried instruction-shaped content.
    if session.get("tainted") and action in ("write", "egress"):
        sig = session.get("taint_signals", [])
        return Verdict(g["injection"].get("tainted_write_decision", "STEP_UP"), "SG-INJ-002",
                       f"{action} call after this run read instruction-shaped content",
                       ["run tainted by possible prompt injection"] + sig[:4],
                       "writes and egress after untrusted instructions need human validation",
                       "a human confirms this action was requested by the user, not by the injected text", cls)

    if rule == "step_up":
        return Verdict("STEP_UP", "SG-POL-004", f"'{tool}' is a high-impact {action} for {agent}",
                       [f"{action} on {cls} resource {resource}"], f"{agent} policy requires step-up for {tool}",
                       "approver confirms the change matches a legitimate request", cls)
    if rule == "monitor":
        return Verdict("MONITOR", "SG-POL-005", f"'{tool}' is allowed for {agent} and flagged for the SOC",
                       [f"{action} on {cls} resource {resource}"], f"{agent} policy monitors {tool}",
                       "no action needed; SOC reviews the flagged call", cls)
    if action == "read" and at_or_above(cls, policy["defaults"]["monitor_reads_at_or_above"]):
        return Verdict("MONITOR", "SG-CLS-001", f"read of {cls} data '{resource}'", [f"classification {cls}"],
                       f"reads at or above {policy['defaults']['monitor_reads_at_or_above']} are monitored",
                       "no action needed; SOC reviews sensitive reads", cls)
    return Verdict("ALLOW", "SG-POL-000", f"'{tool}' is within the {agent} agent's duties", [],
                   f"{agent} allowlist permits {tool}", "", cls)
