"""Job sources. Each module exposes fetch() returning normalized dicts.

Normalized posting shape:
    {source, company, title, location, url, description, posted_at}

`id` is assigned downstream by db.job_id() so the same role listed on two
boards collapses to one row.
"""
from __future__ import annotations

from . import adzuna, ashby, greenhouse, lever, usajobs, workable

ATS_MODULES = {
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "workable": workable,
}

AGGREGATOR_MODULES = {
    "adzuna": adzuna,
    "usajobs": usajobs,
}

__all__ = ["ATS_MODULES", "AGGREGATOR_MODULES"]
