"""SQLite records: drills, reports, claims, conflicts, plans, decisions, replays and Agnes calls."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
  id TEXT PRIMARY KEY,
  drill_id TEXT,
  kind TEXT NOT NULL,
  data TEXT NOT NULL,
  created REAL NOT NULL,
  updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS records_drill_kind ON records(drill_id, kind);
CREATE TABLE IF NOT EXISTS decisions (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  drill_id TEXT, subject_id TEXT, action TEXT, actor TEXT, note TEXT, detail TEXT, at REAL
);
CREATE TABLE IF NOT EXISTS agnes_calls (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  drill_id TEXT, task TEXT, prompt_version TEXT, model_requested TEXT, model_returned TEXT, status TEXT,
  http_status INTEGER, retries INTEGER, latency_ms REAL, tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL,
  error TEXT, fault TEXT, at REAL
);
"""


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


class Store:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()

    def put(self, kind: str, data: dict, drill_id: str | None = None) -> dict:
        now = time.time()
        with self.lock:
            self.db.execute(
                "INSERT INTO records(id, drill_id, kind, data, created, updated) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET data=excluded.data, updated=excluded.updated",
                (data["id"], drill_id, kind, json.dumps(data, ensure_ascii=False), now, now))
            self.db.commit()
        return data

    def get(self, rid: str, kind: str | None = None) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT kind, data FROM records WHERE id=?", (rid,)).fetchone()
        if row is None or (kind and row["kind"] != kind):
            return None
        return json.loads(row["data"])

    def drill_of(self, rid: str) -> str | None:
        with self.lock:
            row = self.db.execute("SELECT drill_id FROM records WHERE id=?", (rid,)).fetchone()
        return row["drill_id"] if row else None

    def list(self, drill_id: str, kind: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT data FROM records WHERE drill_id=? AND kind=? ORDER BY created, rowid",
                                   (drill_id, kind)).fetchall()
        return [json.loads(r["data"]) for r in rows]

    def drills(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT data FROM records WHERE kind='drill' ORDER BY created DESC").fetchall()
        return [json.loads(r["data"]) for r in rows]

    def decide(self, drill_id: str, subject_id: str, action: str, note: str = "", detail: dict | None = None,
               actor: str = "officer") -> None:
        with self.lock:
            self.db.execute("INSERT INTO decisions(drill_id, subject_id, action, actor, note, detail, at) VALUES (?,?,?,?,?,?,?)",
                            (drill_id, subject_id, action, actor, note, json.dumps(detail or {}, ensure_ascii=False), time.time()))
            self.db.commit()

    def decisions(self, drill_id: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT * FROM decisions WHERE drill_id=? ORDER BY seq", (drill_id,)).fetchall()
        return [dict(r) | {"detail": json.loads(r["detail"] or "{}")} for r in rows]

    def log_call(self, drill_id: str | None, rec: dict) -> None:
        cols = ("task", "prompt_version", "model_requested", "model_returned", "status", "http_status", "retries",
                "latency_ms", "tokens_in", "tokens_out", "cost_usd", "error", "fault")
        with self.lock:
            self.db.execute(f"INSERT INTO agnes_calls(drill_id, {', '.join(cols)}, at) VALUES (?, {', '.join('?' * len(cols))}, ?)",
                            (drill_id, *[rec.get(c) for c in cols], time.time()))
            self.db.commit()

    def calls(self, drill_id: str | None = None) -> list[dict]:
        with self.lock:
            if drill_id:
                rows = self.db.execute("SELECT * FROM agnes_calls WHERE drill_id=? ORDER BY seq", (drill_id,)).fetchall()
            else:
                rows = self.db.execute("SELECT * FROM agnes_calls ORDER BY seq").fetchall()
        return [dict(r) for r in rows]
