"""Paths, profile loading, and runtime settings."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILE_DIR = ROOT / "profile"
DATA_DIR = ROOT / "data"
OUT_DIR = ROOT / "out"
DB_PATH = DATA_DIR / "jobs.db"

for _d in (DATA_DIR, OUT_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass
class Settings:
    """Everything tunable, with env-var overrides."""

    # How many fresh postings to try to surface each day.
    daily_target: int = field(default_factory=lambda: _env_int("JOBAGENT_DAILY_TARGET", 150))
    # How many of those get a tailored cover letter written (LLM cost lives here).
    letters_per_day: int = field(default_factory=lambda: _env_int("JOBAGENT_LETTERS", 25))
    # Cold-email drafts per day. Gmail's practical ceiling for a personal account
    # is ~100-150/day total; staying near 20 keeps you out of spam heuristics.
    emails_per_day: int = field(default_factory=lambda: _env_int("JOBAGENT_EMAILS", 15))
    # Minimum match score (0-100) to appear in the review queue at all.
    min_score: int = field(default_factory=lambda: _env_int("JOBAGENT_MIN_SCORE", 45))
    # Drop postings older than this many days.
    max_age_days: int = field(default_factory=lambda: _env_int("JOBAGENT_MAX_AGE_DAYS", 21))
    # Most experience a posting may demand. 1 = strictly 0-1 year roles.
    max_years: int = field(default_factory=lambda: _env_int("JOBAGENT_MAX_YEARS", 1))
    # Parallel HTTP fetches against job boards.
    fetch_workers: int = field(default_factory=lambda: _env_int("JOBAGENT_FETCH_WORKERS", 12))
    # Loopback-only companion server that lets the queue page write back.
    server_port: int = field(default_factory=lambda: _env_int("JOBAGENT_PORT", 8765))
    # Re-probe board tokens this often (days) during the nightly run.
    verify_every_days: int = field(default_factory=lambda: _env_int("JOBAGENT_VERIFY_DAYS", 7))

    # Autofill: the PDF uploaded to application forms, and a persistent browser
    # profile so ATS logins survive between applications.
    resume_pdf: Path = PROFILE_DIR / "resume.pdf"
    browser_profile: Path = DATA_DIR / "browser"

    model: str = os.environ.get("JOBAGENT_MODEL", "claude-opus-5")
    effort: str = os.environ.get("JOBAGENT_EFFORT", "medium")

    adzuna_app_id: str | None = os.environ.get("ADZUNA_APP_ID")
    adzuna_app_key: str | None = os.environ.get("ADZUNA_APP_KEY")
    usajobs_key: str | None = os.environ.get("USAJOBS_API_KEY")
    usajobs_email: str | None = os.environ.get("USAJOBS_EMAIL")

    user_agent: str = "jobagent/1.0 (personal job search)"
    http_timeout: float = 20.0


SETTINGS = Settings()


def load_profile() -> dict:
    with open(PROFILE_DIR / "profile.json", encoding="utf-8") as f:
        return json.load(f)


def load_resume() -> str:
    return (PROFILE_DIR / "resume.md").read_text(encoding="utf-8")
