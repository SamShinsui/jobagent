"""Workable public account API.

Endpoint: https://apply.workable.com/api/v1/widget/accounts/{token}?details=true
Note: Workable descriptions are only returned on the per-job endpoint for some
accounts; we take what the widget gives and let the scorer work from the title
plus whatever body text is present.
"""
from __future__ import annotations

from ..http import get_json
from ..text import strip_html

BASE = "https://apply.workable.com/api/v1/widget/accounts/{token}"


def _clean(raw: str | None) -> str:
    return strip_html(raw)


def fetch(token: str, company_name: str | None = None) -> list[dict]:
    data = get_json(BASE.format(token=token), params={"details": "true"})
    if not isinstance(data, dict):
        return []
    out = []
    for j in data.get("jobs", []):
        loc = ", ".join(filter(None, [j.get("city"), j.get("state"), j.get("country")]))
        out.append({
            "source": "workable",
            "company": company_name or data.get("name") or token.title(),
            "title": (j.get("title") or "").strip(),
            "location": loc or None,
            "url": j.get("url") or j.get("shortlink") or "",
            "description": _clean(j.get("description"))[:20000],
            "posted_at": j.get("published_on") or j.get("created_at"),
        })
    return [j for j in out if j["title"] and j["url"]]
