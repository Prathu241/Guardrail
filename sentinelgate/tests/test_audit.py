"""One test per tamper case the verify CLI must catch, plus forgery cases."""

import hashlib
import json
import shutil

import pytest

from sentinelgate.audit import AuditLog, head_path, main, verify

KEY = b"test-key-not-a-secret"


@pytest.fixture
def log(tmp_path):
    path = tmp_path / "audit.jsonl"
    a = AuditLog(path, key=KEY)
    for i in range(6):
        a.append({"run_id": f"r{i}", "agent": "hr", "tool": "send_email", "decision": "BLOCK" if i % 2 else "ALLOW",
                  "reason": f"reason {i}"})
    return path


def lines(p):
    return p.read_text().splitlines()


def write(p, ls):
    p.write_text("\n".join(ls) + "\n")


def test_intact_verifies(log):
    assert verify(log, KEY)[0]


def test_modification_detected(log):
    ls = lines(log)
    r = json.loads(ls[3])
    r["decision"] = "ALLOW"
    ls[3] = json.dumps(r)
    write(log, ls)
    ok, msg = verify(log, KEY)
    assert not ok and "seq 3" in msg and "MAC" in msg


def test_insertion_detected(log):
    ls = lines(log)
    ls.insert(3, ls[2])
    write(log, ls)
    assert not verify(log, KEY)[0]


def test_deletion_detected(log):
    ls = lines(log)
    del ls[2]
    write(log, ls)
    ok, msg = verify(log, KEY)
    assert not ok and "expected seq 2" in msg


def test_reordering_detected(log):
    ls = lines(log)
    ls[2], ls[3] = ls[3], ls[2]
    write(log, ls)
    assert not verify(log, KEY)[0]


def test_tail_truncation_detected(log):
    write(log, lines(log)[:-1])
    ok, msg = verify(log, KEY)
    assert not ok and "truncated" in msg


def test_recomputed_plain_hash_forgery_detected(log):
    """An attacker who rewrites a record and recomputes a public hash cannot produce a valid HMAC."""
    ls = lines(log)
    r = json.loads(ls[1])
    r["reason"] = "nothing to see"
    body = {k: v for k, v in r.items() if k != "mac"}
    r["mac"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    ls[1] = json.dumps(r)
    write(log, ls)
    assert not verify(log, KEY)[0]


def test_forged_head_detected(log):
    write(log, lines(log)[:-1])
    head = json.loads(head_path(log).read_text())
    head["seq"] -= 1
    head_path(log).write_text(json.dumps(head))
    ok, msg = verify(log, KEY)
    assert not ok and "signature" in msg


def test_missing_head_detected(log):
    head_path(log).unlink()
    assert not verify(log, KEY)[0]


def test_wrong_key_rejected(log):
    assert not verify(log, b"other-key")[0]


def test_cli_exit_codes(log, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SENTINELGATE_AUDIT_KEY", KEY.decode())
    assert main(["verify", str(log)]) == 0
    bad = tmp_path / "bad" / "audit.jsonl"
    bad.parent.mkdir()
    write(bad, lines(log)[:-1])
    shutil.copy(head_path(log), head_path(bad))
    assert main(["verify", str(bad)]) == 1
    assert "FAIL" in capsys.readouterr().out
