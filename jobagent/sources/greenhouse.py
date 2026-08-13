"""Greenhouse public job board API.

Endpoint: https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true
Public, unauthenticated, and the canonical source for the posting — the
`absolute_url` is the real apply page, not an aggregator redirect.
"""
from __future__ import annotations

import html
import re

from ..http import DeadEndpoint, FetchError, get_json  # noqa: F401
from ..text import strip_html

BASE = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"


def _clean(raw: str | None) -> str:
    # Greenhouse returns the body HTML-escaped, so it must be unescaped before
    # tags can be stripped — strip_html handles both, in that order.
    return strip_html(raw)


def fetch(token: str, company_name: str | None = None) -> list[dict]:
    data = get_json(BASE.format(token=token), params={"content": "true"})
    if not isinstance(data, dict):
        raise FetchError(f"unexpected greenhouse payload for {token}")
    out = []
    for j in data.get("jobs", []):
        out.append({
            "source": "greenhouse",
            "company": company_name or token.replace("-", " ").title(),
            "title": j.get("title", "").strip(),
            "location": (j.get("location") or {}).get("name"),
            "url": j.get("absolute_url", ""),
            "description": _clean(j.get("content"))[:20000],
            "posted_at": j.get("updated_at") or j.get("first_published"),
        })
    return [j for j in out if j["title"] and j["url"]]
