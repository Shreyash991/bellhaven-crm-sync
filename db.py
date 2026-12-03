"""SQLite state: every proposal ever made + its decision. This is what makes re-runs safe."""
import datetime
import json
import sqlite3

import config as C

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT UNIQUE NOT NULL,          -- deterministic hash(type, subject, decision basis)
    type TEXT NOT NULL,
    subject TEXT,
    account_id TEXT,
    slug TEXT,
    title TEXT,
    summary TEXT,
    confidence TEXT,
    actions TEXT,                      -- JSON list of API actions executed on approval
    evidence TEXT,                     -- JSON shown to the reviewer
    expected TEXT,                     -- JSON {account_id: {field: value}} checked before writing
    status TEXT NOT NULL DEFAULT 'pending',   -- pending|approved|rejected|failed|superseded
    created_run INTEGER,
    last_seen_run INTEGER,
    created_at TEXT,
    decided_at TEXT,
    decided_by TEXT,
    decision_note TEXT,
    api_log TEXT                       -- JSON: progress + responses (supports safe retry)
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT,
    finished_at TEXT,
    stats TEXT
);
"""
DECIDED = ("approved", "rejected")


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def connect(path=None):
    conn = sqlite3.connect(path or C.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def start_run(conn):
    cur = conn.execute("INSERT INTO runs(started_at) VALUES (?)", (now(),))
    conn.commit()
    return cur.lastrowid


def finish_run(conn, run_id, stats):
    conn.execute("UPDATE runs SET finished_at=?, stats=? WHERE id=?", (now(), json.dumps(stats), run_id))
    conn.commit()


def upsert_proposals(conn, run_id, proposals):
    """Insert new proposals; never resurrect decided ones. Returns counters."""
    c = {"new": 0, "refreshed": 0, "already_decided": 0, "failed_kept": 0, "superseded": 0}
    seen_keys = set()
    for p in proposals:
        seen_keys.add(p["key"])
        row = conn.execute("SELECT id, status FROM proposals WHERE key=?", (p["key"],)).fetchone()
        payload = (json.dumps(p["actions"]), json.dumps(p["evidence"], default=str), json.dumps(p["expected"], default=str))
        if row is None:
            conn.execute(
                "INSERT INTO proposals(key,type,subject,account_id,slug,title,summary,confidence,actions,evidence,"
                "expected,status,created_run,last_seen_run,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,'pending',?,?,?)",
                (p["key"], p["type"], p["subject"], p["account_id"], p["slug"], p["title"], p["summary"],
                 p["confidence"], *payload, run_id, run_id, now()))
            c["new"] += 1
        elif row["status"] in DECIDED:
            c["already_decided"] += 1
        elif row["status"] == "failed":
            conn.execute("UPDATE proposals SET last_seen_run=? WHERE id=?", (run_id, row["id"]))
            c["failed_kept"] += 1
        else:  # pending or superseded -> refresh evidence with today's data, keep it pending
            conn.execute("UPDATE proposals SET actions=?, evidence=?, expected=?, summary=?, title=?, confidence=?, "
                         "status='pending', last_seen_run=? WHERE id=?",
                         (*payload, p["summary"], p["title"], p["confidence"], run_id, row["id"]))
            c["refreshed"] += 1
    # Pending proposals that today's run no longer produces are out of date.
    for row in conn.execute("SELECT id, key FROM proposals WHERE status='pending'").fetchall():
        if row["key"] not in seen_keys:
            conn.execute("UPDATE proposals SET status='superseded' WHERE id=?", (row["id"],))
            c["superseded"] += 1
    conn.commit()
    return c


def get(conn, pid):
    return conn.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()


def set_status(conn, pid, status, note=None, api_log=None, by=None):
    conn.execute("UPDATE proposals SET status=?, decided_at=?, decided_by=?, decision_note=COALESCE(?, decision_note), "
                 "api_log=COALESCE(?, api_log) WHERE id=?",
                 (status, now(), by or C.REVIEWER, note, json.dumps(api_log, default=str) if api_log is not None else None, pid))
    conn.commit()
