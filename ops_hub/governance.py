"""Audit trail for every agent run: what ran, what it called, who approved what.

Three tables in their own SQLite file:
  runs       one row per run, with status, latency, LLM calls and tokens
  events     every tool call, tool error, blocked call and approval step
  approvals  the human-in-the-loop queue

The dashboard and the /runs API read from here. Tool arguments and results
are redacted before they are stored.
"""
import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ops_hub.redact import redact

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, agent TEXT, trigger TEXT, payload TEXT, status TEXT,
    started_at TEXT, ended_at TEXT, latency_ms REAL DEFAULT 0,
    llm_calls INTEGER DEFAULT 0, input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
    tool_calls INTEGER DEFAULT 0, summary TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, ts TEXT, kind TEXT,
    name TEXT, detail TEXT, ms REAL);
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, agent TEXT, requested_at TEXT,
    items TEXT, status TEXT, reviewer TEXT, note TEXT, decided_at TEXT);
"""

FINAL_STATUSES = {"completed", "stopped_by_guardrail", "failed"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean(obj) -> str:
    return redact(json.dumps(obj, ensure_ascii=False, default=str))[:4000]


class Governance:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    # ----- runs -----
    def start_run(self, agent: str, trigger: str, payload: dict) -> str:
        run_id = "run-" + uuid.uuid4().hex[:12]
        with self._conn() as c:
            c.execute("INSERT INTO runs (run_id, agent, trigger, payload, status, started_at) VALUES (?,?,?,?,?,?)",
                      (run_id, agent, trigger, _clean(payload), "running", _now()))
        return run_id

    def add_llm_usage(self, run_id: str, usage: dict | None) -> None:
        usage = usage or {}
        with self._conn() as c:
            c.execute("UPDATE runs SET llm_calls = llm_calls + 1, input_tokens = input_tokens + ?, "
                      "output_tokens = output_tokens + ? WHERE run_id = ?",
                      (usage.get("input_tokens", 0), usage.get("output_tokens", 0), run_id))

    def add_latency(self, run_id: str, ms: float) -> None:
        with self._conn() as c:
            c.execute("UPDATE runs SET latency_ms = latency_ms + ? WHERE run_id = ?", (ms, run_id))

    def set_status(self, run_id: str, status: str, summary: str | None = None, error: str | None = None) -> None:
        ended = _now() if status in FINAL_STATUSES else None
        with self._conn() as c:
            c.execute("UPDATE runs SET status=?, summary=COALESCE(?, summary), error=?, ended_at=? WHERE run_id=?",
                      (status, redact(summary)[:2000] if summary else None, error, ended, run_id))

    def get_run(self, run_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if not row:
                return None
            run = dict(row)
            run["events"] = [dict(r) for r in c.execute("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,))]
            return run

    def list_runs(self, limit: int = 50) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,))]

    # ----- events -----
    def event(self, run_id: str, kind: str, name: str, detail=None, ms: float | None = None) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO events (run_id, ts, kind, name, detail, ms) VALUES (?,?,?,?,?,?)",
                      (run_id, _now(), kind, name, _clean(detail) if detail is not None else None, ms))
            if kind in ("tool_call", "tool_error"):
                c.execute("UPDATE runs SET tool_calls = tool_calls + 1 WHERE run_id=?", (run_id,))

    # ----- approvals -----
    def request_approval(self, run_id: str, agent: str, items: list[dict]) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO approvals (run_id, agent, requested_at, items, status) VALUES (?,?,?,?,?)",
                      (run_id, agent, _now(), _clean(items), "pending"))

    def pending_approval(self, run_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM approvals WHERE run_id=? AND status='pending'", (run_id,)).fetchone()
            return dict(row) if row else None

    def list_approvals(self, status: str = "pending") -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM approvals WHERE status=? ORDER BY id", (status,))]

    def decide_approval(self, run_id: str, approved: bool, reviewer: str, note: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE approvals SET status=?, reviewer=?, note=?, decided_at=? "
                      "WHERE run_id=? AND status='pending'",
                      ("approved" if approved else "rejected", reviewer, redact(note), _now(), run_id))


class Timer:
    def __enter__(self):
        self.start = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.ms = round((time.perf_counter() - self.start) * 1000, 1)
