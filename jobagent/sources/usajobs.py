"""USAJOBS API — federal DS/DE/SWE roles. Free key at developer.usajobs.gov.

Set USAJOBS_API_KEY and USAJOBS_EMAIL. Note: most federal postings require
US citizenship; the scorer treats that as a hard filter when
profile.requires_sponsorship is true.
"""
from __future__ import annotations

from ..config import SETTINGS
from ..http import FetchError, get_json

BASE = "https://data.usajobs.gov/api/search"

SERIES = ["1560", "1550", "2210"]  # Data Science, Computer Science, IT Management


def available() -> bool:
    return bool(SETTINGS.usajobs_key and SETTINGS.usajobs_email)


def fetch(location: str = "Philadelphia, Pennsylvania") -> list[dict]:
    if not available():
        raise FetchError("USAJOBS_API_KEY / USAJOBS_EMAIL not set")
    headers = {
        "Host": "data.usajobs.gov",
        "User-Agent": SETTINGS.usajobs_email,
        "Authorization-Key": SETTINGS.usajobs_key,
    }
    out: list[dict] = []
    for series in SERIES:
        try:
            data = get_json(
                BASE,
                headers=headers,
                params={
                    "JobCategoryCode": series,
                    "LocationName": location,
                    "Radius": 75,
                    "ResultsPerPage": 50,
                    "SortField": "opendate",
                    "SortDirection": "desc",
                },
            )
        except FetchError:
            continue
        items = ((data or {}).get("SearchResult") or {}).get("SearchResultItems", [])
        for item in items:
            d = item.get("MatchedObjectDescriptor") or {}
            locs = d.get("PositionLocation") or []
            out.append({
                "source": "usajobs",
                "company": d.get("OrganizationName") or "US Federal Government",
                "title": (d.get("PositionTitle") or "").strip(),
                "location": (locs[0].get("LocationName") if locs else None),
                "url": d.get("PositionURI", ""),
                "description": " ".join(filter(None, [
                    (d.get("UserArea") or {}).get("Details", {}).get("JobSummary"),
                    (d.get("QualificationSummary") or ""),
                ]))[:20000],
                "posted_at": d.get("PublicationStartDate"),
            })
    return [j for j in out if j["title"] and j["url"]]
