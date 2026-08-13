"""Adzuna aggregator API. Free tier: register at developer.adzuna.com.

Set ADZUNA_APP_ID and ADZUNA_APP_KEY. Free tier is ~1000 calls/month, so the
default query set is deliberately small — 5 role queries x 2 pages = 10 calls
per run, ~300/month on a daily schedule.
"""
from __future__ import annotations

import re

from ..config import SETTINGS
from ..http import FetchError, get_json

BASE = "https://api.adzuna.com/v1/api/jobs/us/search/{page}"
_TAG = re.compile(r"<[^>]+>")

QUERIES = [
    "entry level data scientist",
    "junior data analyst",
    "data engineer new grad",
    "machine learning engineer entry level",
    "software engineer new grad",
]


def available() -> bool:
    return bool(SETTINGS.adzuna_app_id and SETTINGS.adzuna_app_key)


def fetch(where: str = "Philadelphia", pages: int = 2, max_days_old: int = 21) -> list[dict]:
    if not available():
        raise FetchError("ADZUNA_APP_ID / ADZUNA_APP_KEY not set")
    out: list[dict] = []
    for q in QUERIES:
        for page in range(1, pages + 1):
            try:
                data = get_json(
                    BASE.format(page=page),
                    params={
                        "app_id": SETTINGS.adzuna_app_id,
                        "app_key": SETTINGS.adzuna_app_key,
                        "what": q,
                        "where": where,
                        "distance": 60,
                        "max_days_old": max_days_old,
                        "results_per_page": 50,
                        "content-type": "application/json",
                    },
                )
            except FetchError:
                continue
            for j in (data or {}).get("results", []):
                out.append({
                    "source": "adzuna",
                    "company": ((j.get("company") or {}).get("display_name") or "Unknown").strip(),
                    "title": (j.get("title") or "").strip(),
                    "location": (j.get("location") or {}).get("display_name"),
                    "url": j.get("redirect_url", ""),
                    "description": _TAG.sub(" ", j.get("description") or "")[:20000],
                    "posted_at": j.get("created"),
                })
    return [j for j in out if j["title"] and j["url"]]
