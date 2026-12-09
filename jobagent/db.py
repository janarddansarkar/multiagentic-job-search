"""SQLite state. The orchestrator is the only writer of job status."""
import datetime as dt
import hashlib
import json
import sqlite3
from pathlib import Path

from .statuses import Status, can_transition

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    source TEXT, url TEXT UNIQUE NOT NULL,
    title TEXT, company TEXT, location TEXT,
    family TEXT,
    status TEXT NOT NULL,
    raw_json TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS parsed_jd (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id),
    data_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS resume_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    base TEXT, pdf_path TEXT, diff_path TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scores (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id),
    total REAL NOT NULL, breakdown_json TEXT, reasons_json TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id),
    token TEXT NOT NULL, requested_at TEXT NOT NULL,
    replied_at TEXT, decision TEXT
);
CREATE TABLE IF NOT EXISTS applications (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id),
    ats TEXT, outcome TEXT NOT NULL, dry_run INTEGER NOT NULL,
    note TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT REFERENCES jobs(id),
    gmail_id TEXT UNIQUE, label TEXT, summary TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS status_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL, from_status TEXT, to_status TEXT NOT NULL,
    note TEXT, at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
"""


class InvalidTransition(Exception):
    pass


def utcnow() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def connect(path: str = "data/jobagent.db") -> sqlite3.Connection:
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def job_id_for(url: str) -> str:
    norm = url.split("#")[0].split("?")[0].rstrip("/").lower()
    return "J-" + hashlib.sha1(norm.encode()).hexdigest()[:10]


def upsert_new_job(conn, job: dict) -> tuple[str, bool]:
    """Insert a job as NEW. Returns (job_id, created). Existing jobs are left untouched."""
    job_id = job_id_for(job["url"])
    now = utcnow()
    cur = conn.execute(
        "INSERT OR IGNORE INTO jobs (id, source, url, title, company, location, family, status, raw_json, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (job_id, job.get("source"), job["url"], job.get("title"), job.get("company"),
         job.get("location"), job.get("family"), Status.NEW.value, json.dumps(job), now, now),
    )
    created = cur.rowcount == 1
    if created:
        conn.execute(
            "INSERT INTO status_log (job_id, from_status, to_status, note, at) VALUES (?,?,?,?,?)",
            (job_id, None, Status.NEW.value, "discovered", now),
        )
    conn.commit()
    return job_id, created


def get_job(conn, job_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    return dict(row) if row else None


def get_status(conn, job_id: str) -> Status:
    job = get_job(conn, job_id)
    if job is None:
        raise KeyError(job_id)
    return Status(job["status"])


def set_status(conn, job_id: str, to: Status, note: str = "") -> None:
    to = Status(to)
    frm = get_status(conn, job_id)
    if not can_transition(frm, to):
        raise InvalidTransition(f"{job_id}: {frm.value} -> {to.value} is not allowed")
    now = utcnow()
    conn.execute("UPDATE jobs SET status=?, updated_at=? WHERE id=?", (to.value, now, job_id))
    conn.execute(
        "INSERT INTO status_log (job_id, from_status, to_status, note, at) VALUES (?,?,?,?,?)",
        (job_id, frm.value, to.value, note, now),
    )
    conn.commit()


def jobs_with_status(conn, status: Status) -> list[dict]:
    rows = conn.execute("SELECT * FROM jobs WHERE status=? ORDER BY created_at", (Status(status).value,))
    return [dict(r) for r in rows]


def save_parsed(conn, job_id: str, parsed: dict) -> None:
    conn.execute("INSERT OR REPLACE INTO parsed_jd VALUES (?,?,?)", (job_id, json.dumps(parsed), utcnow()))
    conn.commit()


def get_parsed(conn, job_id: str) -> dict | None:
    row = conn.execute("SELECT data_json FROM parsed_jd WHERE job_id=?", (job_id,)).fetchone()
    return json.loads(row["data_json"]) if row else None


def save_resume_version(conn, job_id: str, resume: dict) -> None:
    conn.execute(
        "INSERT INTO resume_versions (job_id, base, pdf_path, diff_path, created_at) VALUES (?,?,?,?,?)",
        (job_id, resume.get("base"), resume.get("pdf_path"), resume.get("diff_path"), utcnow()),
    )
    conn.commit()


def get_resume(conn, job_id: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM resume_versions WHERE job_id=? ORDER BY id DESC LIMIT 1", (job_id,)
    ).fetchone()
    return dict(row) if row else None


def save_score(conn, job_id: str, score: dict) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO scores VALUES (?,?,?,?,?)",
        (job_id, score["total"], json.dumps(score.get("breakdown", {})),
         json.dumps(score.get("reasons", [])), utcnow()),
    )
    conn.commit()


def get_score(conn, job_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM scores WHERE job_id=?", (job_id,)).fetchone()
    if not row:
        return None
    return {"total": row["total"], "breakdown": json.loads(row["breakdown_json"]),
            "reasons": json.loads(row["reasons_json"])}


def create_approval(conn, job_id: str, token: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO approvals (job_id, token, requested_at) VALUES (?,?,?)",
        (job_id, token, utcnow()),
    )
    conn.commit()


def get_approval(conn, job_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM approvals WHERE job_id=?", (job_id,)).fetchone()
    return dict(row) if row else None


def record_decision(conn, job_id: str, decision: str) -> None:
    conn.execute("UPDATE approvals SET decision=?, replied_at=? WHERE job_id=?", (decision, utcnow(), job_id))
    conn.commit()


def record_application(conn, job_id: str, outcome: str, dry_run: bool, ats: str = "", note: str = "") -> None:
    conn.execute(
        "INSERT OR REPLACE INTO applications VALUES (?,?,?,?,?,?)",
        (job_id, ats, outcome, int(dry_run), note, utcnow()),
    )
    conn.commit()


def get_application(conn, job_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM applications WHERE job_id=?", (job_id,)).fetchone()
    return dict(row) if row else None


def record_mail_event(conn, job_id: str, gmail_id: str, label: str, summary: str) -> bool:
    cur = conn.execute(
        "INSERT OR IGNORE INTO mail_events (job_id, gmail_id, label, summary, created_at) VALUES (?,?,?,?,?)",
        (job_id, gmail_id, label, summary, utcnow()),
    )
    conn.commit()
    return cur.rowcount == 1


def count_submitted_since(conn, since_iso: str) -> int:
    """Real (non-dry-run) submissions at or after since_iso. Used for the daily cap."""
    return conn.execute("SELECT COUNT(*) FROM applications WHERE outcome='APPLIED' AND dry_run=0 AND created_at>=?",
                        (since_iso,)).fetchone()[0]
