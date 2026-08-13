"""Rule-based scoring. Deliberately not an LLM call — it runs over thousands of
postings per night and needs to be free and deterministic.

Score is 0-100. Hard filters return None (drop the posting entirely).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache

CLEARANCE = re.compile(
    r"\b(security clearance|ts/sci|top secret|secret clearance|polygraph|"
    r"public trust|q clearance|l clearance)\b", re.I)
CITIZENSHIP = re.compile(
    r"\b(u\.?s\.? citizen(ship)? (is )?(required|only)|must be a u\.?s\.? citizen|"
    r"citizens? only)\b", re.I)
NO_SPONSOR = re.compile(
    r"\b(will not sponsor|unable to sponsor|do(es)? not (provide|offer) sponsorship|"
    r"no visa sponsorship|not able to sponsor)\b", re.I)
YEARS = re.compile(r"(\d+)\s*\+?\s*(?:-\s*\d+\s*)?year", re.I)
INTERN_ONLY = re.compile(r"\b(intern|internship|co-?op|apprenticeship|phd|ph\.d\.)\b", re.I)
# "Software Engineer 3", "Data Scientist Level 4", "Engineer L5" — numeric
# seniority that the word-list markers don't catch.
SENIOR_NUM = re.compile(r"\b(?:level\s*|l)?([3-9])\b", re.I)

US_SIGNALS = (
    "united states", "usa", "u.s.", "philadelphia", "new york", "boston",
    "chicago", "san francisco", "seattle", "austin", "denver", "atlanta",
    "los angeles", "washington dc", "pennsylvania", "new jersey", "virginia",
    "texas", "california", "massachusetts", "illinois", "colorado", "georgia",
    "north carolina", "maryland", "delaware", "florida", "ohio", "arizona",
    "michigan", "minnesota", "oregon", "utah", "tennessee", "remote - us",
    "remote us", "us remote", "nationwide",
)


def _norm(s: str | None) -> str:
    return (s or "").lower()


@lru_cache(maxsize=4096)
def _kw_pattern(kw: str) -> re.Pattern:
    """Word-boundary match so 'c' and 'r' don't hit inside every other word.

    Boundaries are only applied on the sides that start/end with a word
    character, so 'c++', '.net', and 'ci/cd' still match.
    """
    esc = re.escape(kw)
    left = r"\b" if kw[:1].isalnum() else ""
    right = r"\b" if kw[-1:].isalnum() else ""
    return re.compile(f"{left}{esc}{right}", re.I)


def has(text: str, kw: str) -> bool:
    return bool(_kw_pattern(kw).search(text))


def has_any(text: str, kws) -> bool:
    return any(has(text, k) for k in kws)


def _parse_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    txt = raw.strip().replace("Z", "+00:00")
    for cut in (None, 19, 10):
        try:
            dt = datetime.fromisoformat(txt if cut is None else txt[:cut])
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


# "3 months - 2 years", "1-3 years", "6 months to 2 years". The lower bound is
# what matters: a range starting at 3 months is open to a new grad, but reading
# only the upper bound drops it.
YEAR_RANGE = re.compile(
    r"(\d+)\s*(months?|years?)?\s*(?:-|–|—|to)\s*(\d+)\s*\+?\s*years?", re.I)


def _min_years_required(text: str) -> int | None:
    """Smallest experience floor the posting states, in years.

    Takes the minimum deliberately — a posting saying "0-2 years" in one place
    and "3+ preferred" in another is still open to a new grad, so we read it the
    generous way and let the prose filters catch genuinely senior roles.
    """
    hits: list[int] = []

    for m in YEAR_RANGE.finditer(text):
        low, unit = int(m.group(1)), (m.group(2) or "years").lower()
        hits.append(0 if unit.startswith("month") else low)

    for m in YEARS.finditer(text):
        n = int(m.group(1))
        if n <= 20:
            hits.append(n)

    return min(hits) if hits else None


# Seniority stated in prose rather than a year count. This is what let a senior
# Forward Deployed Engineer role reach the top of the queue: it never wrote
# "5+ years", it wrote "extensive industry experience".
SENIOR_PROSE = re.compile(
    r"\b("
    r"extensive[\w\s,-]{0,40}?experience"
    r"|significant[\w\s,-]{0,30}?experience"
    r"|demonstrated (?:industry|professional)[\w\s,-]{0,30}?experience"
    r"|substantial experience"
    r"|proven track record"
    r"|deep (?:expertise|experience|domain knowledge)"
    r"|seasoned (?:professional|engineer|practitioner)"
    r"|expert[- ]level"
    r"|industry veteran"
    r"|demonstrated (?:history|record) of leading"
    r"|experience (?:leading|managing) (?:a )?(?:teams?|engineers?)"
    r"|(?:not|isn'?t) an entry[- ]level"
    r"|(?:not|isn'?t) a junior"
    r"|this is a senior"
    r")\b", re.I)

# Postings that rule out new grads in words. Checked FIRST and unconditionally:
# Databricks' senior FDE role says "It is not intended for internship, new
# graduate, or entry-level applicants" — the entry-welcome patterns below would
# otherwise match "entry-level" inside its own negation and score it *up*.
EXCLUDES_ENTRY = re.compile(
    r"("
    r"not intended for[^.]{0,80}?(?:intern|new grad|entry[- ]level)"
    r"|(?:not|isn'?t)\s+(?:an?\s+)?(?:entry[- ]level|junior|new grad)"
    r"|(?:intended|designed|looking) for experienced"
    r"|for experienced (?:engineers|professionals|candidates|practitioners|hires)"
    r"|(?:no|not (?:open|available|suitable)) (?:for |to )?(?:new grad|entry[- ]level)"
    r"|experienced (?:engineers|professionals|hires) only"
    r")", re.I)

# Explicit welcome signals. A posting that says this outranks a stray prose hit.
ENTRY_PROSE = re.compile(
    r"\b("
    r"new grad(?:uate)?s? (?:are )?(?:welcome|encouraged)"
    r"|recent grad(?:uate)?s?"
    r"|no (?:prior )?experience (?:is )?(?:required|necessary)"
    r"|entry[- ]level"
    r"|early(?:[- ]in[- ])?career"
    r"|0\s*-\s*[12] years?"
    r"|university (?:grad|hire|program)"
    r"|campus hire"
    r")\b", re.I)


def score(job: dict, profile: dict, max_age_days: int = 21,
          max_years: int = 1) -> tuple[int, list[str]] | None:
    title = _norm(job.get("title"))
    loc = _norm(job.get("location"))
    desc = _norm(job.get("description"))
    blob = f"{title} {desc}"
    reasons: list[str] = []

    # ---------- hard filters ----------
    if not has_any(title, profile["target_titles"]):
        return None
    if INTERN_ONLY.search(title):
        return None
    if has_any(title, profile["senior_markers"]):
        return None
    # Ignore 4-digit years (e.g. "2026 New Grad") when looking for a level number.
    if SENIOR_NUM.search(re.sub(r"\b\d{4}\b", " ", title)):
        return None

    # Highest priority: the posting explicitly rules out new grads. This is
    # checked before the entry-welcome signals, because the exclusion sentence
    # usually contains the words "entry-level" or "new graduate" itself.
    if EXCLUDES_ENTRY.search(desc):
        return None

    entry_title = has_any(title, profile["entry_level_markers"])
    entry_prose = bool(ENTRY_PROSE.search(desc))

    yrs = _min_years_required(desc)
    if yrs is not None and yrs > max_years:
        return None

    # Prose seniority is a hard filter too, unless the posting also says in so
    # many words that new grads are welcome — an explicit welcome outranks a
    # stray "proven track record" in a boilerplate paragraph.
    if SENIOR_PROSE.search(desc) and not (entry_title or entry_prose):
        return None

    # A role named for a foreign country is out even when it says "Remote" —
    # "Remote - Spain" is a Spanish contract, not a US-eligible opening. But
    # multi-region posts like "United States; Canada" are genuinely open here,
    # so a US signal anywhere in the location overrides the exclusion.
    if has_any(loc, profile["locations_excluded"]) and not has_any(loc, US_SIGNALS):
        return None

    posted = _parse_dt(job.get("posted_at"))
    if posted and posted < datetime.now(timezone.utc) - timedelta(days=max_age_days):
        return None

    if profile.get("exclude_clearance_roles") and CLEARANCE.search(desc):
        return None
    if profile.get("requires_sponsorship") and (NO_SPONSOR.search(desc) or CITIZENSHIP.search(desc)):
        return None

    # ---------- scoring ----------
    pts = 30  # baseline: it's a targeted title that survived the filters

    # Seniority fit (0-22)
    if entry_title:
        pts += 20
        reasons.append("explicitly entry-level / new-grad")
    elif entry_prose:
        pts += 18
        reasons.append("description welcomes new grads")
    elif yrs is not None:
        pts += 16
        reasons.append(f"{yrs} yr{'s' if yrs != 1 else ''} experience required")
    else:
        pts += 8
        reasons.append("no explicit experience floor")
    if entry_prose and entry_title:
        pts += 2  # title and body agree

    # Skill overlap (0-30), weighted so breadth across categories beats
    # repeating one keyword.
    matched: list[str] = []
    for kws in profile["skills"].values():
        hits = [k for k in kws if has(blob, k)]
        if hits:
            matched.extend(hits[:4])
            pts += min(len(hits) * 2, 8)
    pts = min(pts, 80)
    if matched:
        reasons.append("skills: " + ", ".join(sorted(set(matched))[:8]))

    # Location fit (0-12)
    if "remote" in loc or "remote" in desc[:600]:
        pts += 10
        reasons.append("remote")
    elif any(p in loc for p in ("philadelphia", "philly")):
        pts += 12
        reasons.append("Philadelphia")
    elif has_any(loc, profile["locations_preferred"]):
        pts += 7
        reasons.append("preferred region")

    # Freshness (0-8)
    if posted:
        age = (datetime.now(timezone.utc) - posted).days
        if age <= 3:
            pts += 8
            reasons.append("posted in last 3 days")
        elif age <= 7:
            pts += 5
            reasons.append("posted this week")
        elif age <= 14:
            pts += 2

    # Domain bonus (0-6) — the resume's utility/energy work is a real edge
    if has_any(blob, profile["industries_of_interest"]):
        pts += 6
        reasons.append("industry overlap with your co-op experience")

    return min(pts, 100), reasons
