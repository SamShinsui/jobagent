"""Lever public postings API.

Endpoint: https://api.lever.co/v0/postings/{token}?mode=json
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..http import get_json
from ..text import strip_html

BASE = "https://api.lever.co/v0/postings/{token}"


def _clean(raw: str | None) -> str:
    return strip_html(raw)


def fetch(token: str, company_name: str | None = None) -> list[dict]:
    data = get_json(BASE.format(token=token), params={"mode": "json"})
    if not isinstance(data, list):
        return []
    out = []
    for j in data:
        cats = j.get("categories") or {}
        created = j.get("createdAt")
        posted = None
        if isinstance(created, (int, float)):
            posted = datetime.fromtimestamp(created / 1000, tz=timezone.utc).isoformat()
        body = " ".join(filter(None, [
            _clean(j.get("descriptionPlain") or j.get("description")),
            _clean(j.get("additionalPlain") or j.get("additional")),
        ]))
        out.append({
            "source": "lever",
            "company": company_name or token.replace("-", " ").title(),
            "title": (j.get("text") or "").strip(),
            "location": cats.get("location"),
            "url": j.get("hostedUrl") or j.get("applyUrl") or "",
            "description": body[:20000],
            "posted_at": posted,
        })
    return [j for j in out if j["title"] and j["url"]]
