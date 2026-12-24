"""SQLite log of every command, action and benchmark trial.

Writes go to a background thread through a queue, so logging never sits on the
latency path. Reads open their own connection (WAL mode lets both run at once).
"""
import json
import os
import platform
import queue
import sqlite3
import threading
import time

from .config import _ROOT

DB_PATH = os.path.join(_ROOT, "data", "agent.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
  id INTEGER PRIMARY KEY, started_at TEXT, model TEXT, mode TEXT, stt TEXT, host_info TEXT);
CREATE TABLE IF NOT EXISTS commands(
  id INTEGER PRIMARY KEY, session_id INTEGER REFERENCES sessions(id), created_at TEXT,
  instruction TEXT, mode TEXT, grounding TEXT, speculative INT, spec_kept INT, fastpath INT, steps INT, stale_replans INT,
  transcript_ms INT, request_ms INT, first_token_ms INT, first_action_ms INT, total_ms INT,
  input_tokens INT, output_tokens INT, status TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS actions(
  id INTEGER PRIMARY KEY, command_id INTEGER REFERENCES commands(id), seq INT, op TEXT, args TEXT,
  x INT, y INT, at_ms INT, stale_skipped INT);
CREATE TABLE IF NOT EXISTS bench_runs(
  id INTEGER PRIMARY KEY, started_at TEXT, model TEXT, input TEXT, flags TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS bench_trials(
  id INTEGER PRIMARY KEY, run_id INTEGER REFERENCES bench_runs(id), pipeline TEXT, kind TEXT, phrase TEXT, grounding TEXT,
  success INT, app_first_action_ms INT, first_token_ms INT, total_ms INT, steps INT, stale_replans INT);
CREATE INDEX IF NOT EXISTS idx_commands_session ON commands(session_id);
CREATE INDEX IF NOT EXISTS idx_trials_run ON bench_trials(run_id);
"""


def connect(path=DB_PATH) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


class Database:
    def __init__(self, path=DB_PATH):
        self.path = path
        self._q: queue.Queue = queue.Queue()
        self._con = connect(path)
        self.session_id = None
        threading.Thread(target=self._writer, daemon=True, name="db").start()

    # ---- writes (non-blocking) -------------------------------------------------
    def _writer(self):
        while True:
            fn, args = self._q.get()
            try:
                fn(*args)
                self._con.commit()
            except Exception as e:  # never let logging take the agent down
                print(f"[db] {type(e).__name__}: {e}", flush=True)

    def start_session(self, model, mode, stt):
        cur = self._con.execute(
            "INSERT INTO sessions(started_at, model, mode, stt, host_info) VALUES (?,?,?,?,?)",
            (now(), model, mode, stt, f"{platform.platform()} | {platform.processor()}"))
        self._con.commit()
        self.session_id = cur.lastrowid
        return self.session_id

    def log_command(self, r: dict):
        self._q.put((self._insert_command, (dict(r),)))

    def _insert_command(self, r):
        cur = self._con.execute(
            """INSERT INTO commands(session_id, created_at, instruction, mode, grounding, speculative, spec_kept,
               fastpath, steps, stale_replans, transcript_ms, request_ms, first_token_ms, first_action_ms, total_ms,
               input_tokens, output_tokens, status, error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (self.session_id, now(), r.get("instruction"), r.get("mode"), r.get("grounding"),
             int(bool(r.get("speculative"))),
             int(bool(r.get("spec_kept"))), int(bool(r.get("fastpath"))), r.get("steps"), r.get("stale_replans", 0),
             r.get("transcript_ms"), r.get("request_ms"), r.get("first_token_ms"), r.get("first_action_ms"),
             r.get("total_ms"), r.get("input_tokens"), r.get("output_tokens"), r.get("status", "ok"), r.get("error")))
        for i, a in enumerate(r.get("action_rows", [])):
            self._con.execute(
                "INSERT INTO actions(command_id, seq, op, args, x, y, at_ms, stale_skipped) VALUES (?,?,?,?,?,?,?,?)",
                (cur.lastrowid, i, a["op"], a["args"], a.get("x"), a.get("y"), a.get("at_ms"), int(a.get("stale", 0))))

    # ---- benchmark (synchronous, called once per run) ------------------------------
    def save_bench(self, model, input_mode, flags: dict, notes, trials: list[dict]):
        cur = self._con.execute("INSERT INTO bench_runs(started_at, model, input, flags, notes) VALUES (?,?,?,?,?)",
                                (now(), model, input_mode, json.dumps(flags), notes))
        for t in trials:
            self._con.execute(
                """INSERT INTO bench_trials(run_id, pipeline, kind, phrase, grounding, success, app_first_action_ms,
                   first_token_ms, total_ms, steps, stale_replans) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (cur.lastrowid, t["mode"], t["kind"], t["phrase"], t.get("grounding"), int(bool(t["success"])),
                 t.get("app_first_action_ms"), t.get("first_token_ms"), t.get("total_ms"), t.get("steps"),
                 t.get("stale_replans", 0)))
        self._con.commit()
        return cur.lastrowid


def query(sql, params=(), path=DB_PATH) -> list[dict]:
    con = connect(path)
    try:
        return [dict(r) for r in con.execute(sql, params).fetchall()]
    finally:
        con.close()
