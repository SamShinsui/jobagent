"""SQLite store. One row per posting, deduped on a stable content hash."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id            TEXT PRIMARY KEY,
    source        TEXT NOT NULL,
    company       TEXT NOT NULL,
    title         TEXT NOT NULL,
    location      TEXT,
    url           TEXT NOT NULL,
    description   TEXT,
    posted_at     TEXT,
    first_seen    TEXT NOT NULL,
    score         INTEGER DEFAULT 0,
    score_reasons TEXT,
    status        TEXT NOT NULL DEFAULT 'new',   -- new|queued|applied|skipped|closed
    applied_at    TEXT,
    notes         TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_score  ON jobs(score DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_seen   ON jobs(first_seen DESC);

CREATE TABLE IF NOT EXISTS materials (
    job_id        TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    cover_letter  TEXT,
    bullets       TEXT,        -- JSON list of tailored resume bullets
    why_match     TEXT,
    email_subject TEXT,
    email_body    TEXT,
    generated_at  TEXT
);

CREATE TABLE IF NOT EXISTS contacts (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id   TEXT REFERENCES jobs(id) ON DELETE CASCADE,
    name     TEXT,
    title    TEXT,
    email    TEXT,
    source   TEXT,
    UNIQUE(job_id, email)
);

CREATE TABLE IF NOT EXISTS outreach (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id         TEXT REFERENCES jobs(id) ON DELETE CASCADE,
    contact_email  TEXT,
    subject        TEXT,
    body           TEXT,
    gmail_draft_id TEXT,
    created_at     TEXT,
    status         TEXT DEFAULT 'draft'   -- draft|sent|replied|skipped
);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT,
    finished_at TEXT,
    seen        INTEGER DEFAULT 0,
    new_jobs    INTEGER DEFAULT 0,
    letters     INTEGER DEFAULT 0,
    drafts      INTEGER DEFAULT 0,
    detail      TEXT
);
"""

_WS = re.compile(r"[^a-z0-9]+")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def job_id(company: str, title: str, location: str | None) -> str:
    """Stable across runs and across sources that list the same role."""
    key = "|".join(_WS.sub(" ", (p or "").lower()).strip() for p in (company, title, location or ""))
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)


def upsert_jobs(rows: list[dict]) -> int:
    """Insert new postings. Returns the count that were genuinely new."""
    if not rows:
        return 0
    inserted = 0
    with connect() as conn:
        for r in rows:
            cur = conn.execute(
                """INSERT OR IGNORE INTO jobs
                   (id, source, company, title, location, url, description,
                    posted_at, first_seen, score, score_reasons)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    r["id"], r["source"], r["company"], r["title"], r.get("location"),
                    r["url"], r.get("description"), r.get("posted_at"), now(),
                    r.get("score", 0), json.dumps(r.get("score_reasons", [])),
                ),
            )
            inserted += cur.rowcount
    return inserted


def update_score(job_id_: str, score: int, reasons: list[str]) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE jobs SET score = ?, score_reasons = ? WHERE id = ?",
            (score, json.dumps(reasons), job_id_),
        )


def jobs_needing_materials(limit: int, min_score: int) -> list[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(
            """SELECT j.* FROM jobs j
               LEFT JOIN materials m ON m.job_id = j.id
               WHERE m.job_id IS NULL AND j.score >= ? AND j.status = 'new'
               ORDER BY j.score DESC, j.first_seen DESC
               LIMIT ?""",
            (min_score, limit),
        ).fetchall()


def save_materials(job_id_: str, data: dict) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT INTO materials
                 (job_id, cover_letter, bullets, why_match, email_subject, email_body, generated_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(job_id) DO UPDATE SET
                 cover_letter=excluded.cover_letter, bullets=excluded.bullets,
                 why_match=excluded.why_match, email_subject=excluded.email_subject,
                 email_body=excluded.email_body, generated_at=excluded.generated_at""",
            (
                job_id_, data.get("cover_letter"), json.dumps(data.get("bullets", [])),
                data.get("why_match"), data.get("email_subject"), data.get("email_body"), now(),
            ),
        )


def queue(min_score: int, limit: int = 300) -> list[sqlite3.Row]:
    """The morning review queue: scored jobs you haven't acted on yet."""
    with connect() as conn:
        return conn.execute(
            """SELECT j.*, m.cover_letter, m.bullets, m.why_match,
                      m.email_subject, m.email_body
               FROM jobs j LEFT JOIN materials m ON m.job_id = j.id
               WHERE j.status IN ('new','queued') AND j.score >= ?
               ORDER BY (m.job_id IS NULL), j.score DESC, j.first_seen DESC
               LIMIT ?""",
            (min_score, limit),
        ).fetchall()


def set_status(job_id_: str, status: str, notes: str | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE jobs SET status = ?, applied_at = ?, notes = COALESCE(?, notes) WHERE id = ?",
            (status, now() if status == "applied" else None, notes, job_id_),
        )


def record_outreach(job_id_: str, email: str, subject: str, body: str, draft_id: str | None) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT INTO outreach (job_id, contact_email, subject, body, gmail_draft_id, created_at)
               VALUES (?,?,?,?,?,?)""",
            (job_id_, email, subject, body, draft_id, now()),
        )


def start_run() -> int:
    with connect() as conn:
        cur = conn.execute("INSERT INTO runs (started_at) VALUES (?)", (now(),))
        return int(cur.lastrowid)


def finish_run(run_id: int, **kw) -> None:
    with connect() as conn:
        conn.execute(
            """UPDATE runs SET finished_at=?, seen=?, new_jobs=?, letters=?, drafts=?, detail=?
               WHERE id=?""",
            (now(), kw.get("seen", 0), kw.get("new_jobs", 0), kw.get("letters", 0),
             kw.get("drafts", 0), json.dumps(kw.get("detail", {})), run_id),
        )


def stats() -> dict:
    with connect() as conn:
        row = conn.execute(
            """SELECT COUNT(*) total,
                      SUM(status='applied') applied,
                      SUM(status='new')     pending,
                      SUM(status='skipped') skipped
               FROM jobs"""
        ).fetchone()
        return {k: (row[k] or 0) for k in row.keys()}
