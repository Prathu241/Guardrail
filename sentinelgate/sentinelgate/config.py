"""Runtime configuration (environment variables only) and the hot-reloading YAML policy store."""

import os
import threading
from pathlib import Path

import yaml

OUTCOMES = {"allow", "monitor", "step_up", "block"}
CLASSIFICATIONS = ["Public", "Internal", "Confidential", "Restricted"]


def env_path(name: str, default: str) -> Path:
    return Path(os.environ.get(name) or default)


def policy_path() -> Path:
    return env_path("SENTINELGATE_POLICY", str(Path(__file__).resolve().parent.parent / "config" / "policy.yaml"))


def audit_log_path() -> Path:
    return env_path("SENTINELGATE_AUDIT_LOG", "audit/audit.jsonl")


def audit_key_path() -> Path:
    return env_path("SENTINELGATE_AUDIT_KEY_FILE", ".sentinel/sentinelgate-audit.key")


class PolicyError(ValueError):
    pass


def validate(doc: object) -> dict:
    """Raise PolicyError with a plain explanation if the policy is not usable; return it otherwise."""
    if not isinstance(doc, dict):
        raise PolicyError("policy must be a YAML mapping")
    agents = doc.get("agents")
    if not isinstance(agents, dict) or not agents:
        raise PolicyError("'agents' must be a non-empty mapping of agent id -> tool rules")
    for agent, tools in agents.items():
        if not isinstance(tools, dict):
            raise PolicyError(f"agents.{agent} must map tool names to one of {sorted(OUTCOMES)}")
        for tool, outcome in tools.items():
            if outcome not in OUTCOMES:
                raise PolicyError(f"agents.{agent}.{tool}: {outcome!r} is not one of {sorted(OUTCOMES)}")
    g = doc.get("guardrails")
    if not isinstance(g, dict):
        raise PolicyError("'guardrails' section is required")
    for key in ("external_email", "public_exposure", "audit_integrity", "injection"):
        if not isinstance(g.get(key), dict):
            raise PolicyError(f"guardrails.{key} is required")
    d = doc.get("defaults") or {}
    for key in ("unknown_resource_classification", "monitor_reads_at_or_above"):
        if d.get(key) not in CLASSIFICATIONS:
            raise PolicyError(f"defaults.{key} must be one of {CLASSIFICATIONS}")
    fm = doc.get("failure_mode") or {}
    if fm.get("default", "closed") not in ("open", "closed"):
        raise PolicyError("failure_mode.default must be 'open' or 'closed'")
    for tool, entry in (fm.get("tools") or {}).items():
        if not isinstance(entry, dict) or entry.get("mode") not in ("open", "closed"):
            raise PolicyError(f"failure_mode.tools.{tool}.mode must be 'open' or 'closed'")
    return doc


class PolicyStore:
    """Re-reads the policy file whenever it changes. Invalid edits are rejected; the last valid policy stays."""

    def __init__(self, path: Path | None = None, on_event=None):
        self.path = path or policy_path()
        self.on_event = on_event  # callback(kind: str, detail: dict) for the audit trail
        self._lock = threading.Lock()
        self._mtime: int | None = None
        self._policy: dict | None = None
        self.version = 0

    def get(self) -> dict:
        with self._lock:
            try:
                mtime = self.path.stat().st_mtime_ns
            except OSError as e:
                if self._policy is None:
                    raise PolicyError(f"policy file {self.path} unreadable: {e}") from e
                return self._policy  # keep enforcing the last valid policy
            if mtime == self._mtime:
                return self._policy  # type: ignore[return-value]
            self._mtime = mtime
            try:
                doc = validate(yaml.safe_load(self.path.read_text()))
            except (yaml.YAMLError, PolicyError) as e:
                self._emit("policy_rejected", {"path": str(self.path), "error": str(e), "kept_version": self.version})
                if self._policy is None:
                    raise PolicyError(str(e)) from e
                return self._policy
            self._policy = doc
            self.version += 1
            self._emit("policy_loaded", {"path": str(self.path), "version": self.version})
            return doc

    def _emit(self, kind: str, detail: dict) -> None:
        if self.on_event is not None:
            try:
                self.on_event(kind, detail)
            except Exception as e:  # noqa: BLE001
                print(f"sentinelgate: policy event hook failed: {e!r}", flush=True)
