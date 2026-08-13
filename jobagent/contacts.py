"""Contact list for cold outreach.

Deliberately manual. Automated email-address discovery means either scraping
LinkedIn (against their ToS, and it gets accounts restricted) or pattern-guessing
addresses, which bounces and hurts your sending reputation. You find the person;
the agent writes and drafts the email.

data/contacts.csv columns:
    company,name,title,email,notes

Matching is on normalized company name, so one row covers every open role at
that company.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

from .config import DATA_DIR

CONTACTS_CSV = DATA_DIR / "contacts.csv"
_NORM = re.compile(r"[^a-z0-9]+")

HEADER = ["company", "name", "title", "email", "notes"]


def _key(name: str) -> str:
    s = _NORM.sub(" ", (name or "").lower()).strip()
    for suffix in (" inc", " llc", " ltd", " corp", " corporation", " co", " group", " labs"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    return s.strip()


def ensure_file() -> Path:
    if not CONTACTS_CSV.exists():
        with open(CONTACTS_CSV, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(HEADER)
    return CONTACTS_CSV


def load() -> dict[str, list[dict]]:
    ensure_file()
    by_company: dict[str, list[dict]] = {}
    with open(CONTACTS_CSV, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            email = (row.get("email") or "").strip()
            if not email or "@" not in email:
                continue
            by_company.setdefault(_key(row.get("company", "")), []).append({
                "name": (row.get("name") or "").strip(),
                "title": (row.get("title") or "").strip(),
                "email": email,
                "notes": (row.get("notes") or "").strip(),
            })
    return by_company


def for_company(company: str, index: dict[str, list[dict]] | None = None) -> list[dict]:
    index = index if index is not None else load()
    return index.get(_key(company), [])
