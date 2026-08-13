"""Ashby public job board API.

Endpoint: https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true
"""
from __future__ import annotations

from ..http import get_json
from ..text import strip_html

BASE = "https://api.ashbyhq.com/posting-api/job-board/{token}"


def _clean(raw: str | None) -> str:
    return strip_html(raw)


def fetch(token: str, company_name: str | None = None) -> list[dict]:
    data = get_json(BASE.format(token=token), params={"includeCompensation": "true"})
    if not isinstance(data, dict):
        return []
    out = []
    for j in data.get("jobs", []):
        out.append({
            "source": "ashby",
            "company": company_name or j.get("organizationName") or token.title(),
            "title": (j.get("title") or "").strip(),
            "location": j.get("location") or (j.get("address") or {}).get("postalAddress", {}).get("addressLocality"),
            "url": j.get("jobUrl") or j.get("applyUrl") or "",
            "description": _clean(j.get("descriptionHtml") or j.get("descriptionPlain"))[:20000],
            "posted_at": j.get("publishedAt") or j.get("updatedAt"),
        })
    return [j for j in out if j["title"] and j["url"]]
