"""Tamper-evident audit log: HMAC-SHA256 chained JSON Lines plus a separately signed head file.

Every record carries `prev` (the previous record's MAC) and `mac` = HMAC(key, canonical JSON of the record
without `mac`). The head file `<log>.head` holds the last seq and MAC, signed with a key derived from the audit
key for that purpose only. Verification detects:
  modify    the MAC of the edited record no longer matches (recomputing it needs the secret key)
  insert    seq duplicates / chain link breaks
  delete    seq gap / chain link breaks
  reorder   seq out of order / chain link breaks
  truncate  the signed head names a later record than the last one in the log

CLI:  sentinelgate-audit verify LOG | show LOG | export LOG [--format ecs]
The key comes from $SENTINELGATE_AUDIT_KEY, else the file $SENTINELGATE_AUDIT_KEY_FILE (created on first use).
"""

import argparse
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path

from sentinelgate.config import audit_key_path

GENESIS = "0" * 64


def load_key(create: bool = True) -> bytes:
    if value := os.environ.get("SENTINELGATE_AUDIT_KEY"):
        return value.encode()
    path = audit_key_path()
    if not path.exists():
        if not create:
            raise FileNotFoundError(f"audit key not found: set SENTINELGATE_AUDIT_KEY or create {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text().strip().encode()


def _canonical(record: dict) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()


def record_mac(key: bytes, record: dict) -> str:
    body = {k: v for k, v in record.items() if k != "mac"}
    return hmac.new(key, _canonical(body), hashlib.sha256).hexdigest()


def head_key(key: bytes) -> bytes:
    return hmac.new(key, b"sentinelgate-audit-head-v1", hashlib.sha256).digest()


def head_sig(key: bytes, seq: int, mac: str) -> str:
    return hmac.new(head_key(key), f"{seq}|{mac}".encode(), hashlib.sha256).hexdigest()


def head_path(log: Path) -> Path:
    return log.with_name(log.name + ".head")


class AuditLog:
    """Append-only writer. Resumes the chain from an existing log."""

    def __init__(self, path: Path, key: bytes | None = None):
        self.path = Path(path)
        self.key = key or load_key()
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.seq, self.prev = -1, GENESIS
        if self.path.exists():
            lines = [ln for ln in self.path.read_text().splitlines() if ln.strip()]
            if lines:
                last = json.loads(lines[-1])
                self.seq, self.prev = int(last["seq"]), last["mac"]

    def append(self, fields: dict) -> dict:
        with self._lock:
            record = {"seq": self.seq + 1, "ts": datetime.now(UTC).isoformat(timespec="milliseconds")}
            record.update(fields)
            record["prev"] = self.prev
            record["mac"] = record_mac(self.key, record)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                f.flush()
                os.fsync(f.fileno())
            self.seq, self.prev = record["seq"], record["mac"]
            head = {"seq": self.seq, "mac": self.prev, "sig": head_sig(self.key, self.seq, self.prev)}
            tmp = head_path(self.path).with_suffix(".tmp")
            tmp.write_text(json.dumps(head))
            os.replace(tmp, head_path(self.path))
            return record


def verify(log: Path, key: bytes) -> tuple[bool, str]:
    """Return (ok, message). The message names the first bad record and what is wrong."""
    prev, expected_seq, last_mac = GENESIS, 0, GENESIS
    lines = log.read_text(encoding="utf-8").splitlines()
    for lineno, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            return False, f"line {lineno}: not valid JSON"
        where = f"line {lineno} (seq {rec.get('seq')})"
        if "mac" not in rec or "prev" not in rec or "seq" not in rec:
            return False, f"{where}: missing integrity fields"
        if not hmac.compare_digest(str(rec["mac"]), record_mac(key, rec)):
            return False, f"{where}: MAC mismatch - record was modified or forged"
        if rec["seq"] != expected_seq:
            kind = "duplicate/inserted" if rec["seq"] < expected_seq else "gap - record(s) deleted or reordered"
            return False, f"{where}: expected seq {expected_seq}, found {rec['seq']} ({kind})"
        if rec["prev"] != prev:
            return False, f"{where}: chain broken - prev does not match the MAC of the record before it"
        prev, last_mac, expected_seq = rec["mac"], rec["mac"], expected_seq + 1
    hp = head_path(log)
    if not hp.exists():
        return False, f"signed head {hp.name} missing - cannot rule out truncation"
    try:
        head = json.loads(hp.read_text())
    except json.JSONDecodeError:
        return False, f"signed head {hp.name} is not valid JSON"
    if not hmac.compare_digest(str(head.get("sig", "")), head_sig(key, int(head.get("seq", -2)), str(head.get("mac")))):
        return False, f"signed head {hp.name}: signature invalid - head was forged"
    last_seq = expected_seq - 1
    if head["seq"] != last_seq or head["mac"] != last_mac:
        return False, f"log ends at seq {last_seq} but signed head says seq {head['seq']} - log truncated or head stale"
    return True, f"OK: {expected_seq} records, chain and signed head intact"


def to_ecs(rec: dict) -> dict:
    """Map a record to an ECS-style document for SIEM ingestion."""
    return {
        "@timestamp": rec.get("ts"),
        "event": {
            "kind": "event",
            "category": ["intrusion_detection"] if rec.get("decision") in ("BLOCK", "STEP_UP") else ["process"],
            "action": rec.get("tool"),
            "outcome": "failure" if rec.get("decision") == "BLOCK" else "success",
            "sequence": rec.get("seq"),
            "reason": rec.get("reason"),
        },
        "rule": {"id": rec.get("rule_id"), "ruleset": "sentinelgate"},
        "user": {"name": rec.get("agent")},
        "labels": {"run_id": rec.get("run_id"), "decision": rec.get("decision")},
        "sentinelgate": {k: rec.get(k) for k in ("resource", "action", "classification", "signals", "risk_score", "executed", "approved", "remediation")},
        "hash": {"hmac_sha256": rec.get("mac")},
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="sentinelgate-audit", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("verify", "show", "export"):
        s = sub.add_parser(name)
        s.add_argument("log", type=Path)
        if name == "export":
            s.add_argument("--format", choices=["ecs", "ndjson"], default="ecs")
    a = p.parse_args(argv)
    if not a.log.exists():
        print(f"FAIL: {a.log} does not exist")
        return 2
    if a.cmd == "verify":
        try:
            key = load_key(create=False)
        except FileNotFoundError as e:
            print(f"FAIL: {e}")
            return 2
        ok, msg = verify(a.log, key)
        print(("PASS: " if ok else "FAIL: ") + msg)
        return 0 if ok else 1
    records = [json.loads(ln) for ln in a.log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if a.cmd == "export":
        for r in records:
            print(json.dumps(to_ecs(r) if a.format == "ecs" else r))
        return 0
    for r in records:  # show
        print(f"#{r.get('seq'):>4} {r.get('ts')} {r.get('decision', ''):8} {r.get('agent', ''):10} {r.get('tool', ''):22} {r.get('rule_id', '')}")
        print(f"      {r.get('reason', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
