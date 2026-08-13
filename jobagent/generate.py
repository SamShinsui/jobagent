"""Cover letters, tailored bullets, and cold-email drafts via the Claude API.

Bulk letter generation goes through the Message Batches API: this is a nightly
job with no latency requirement, and batches run at 50% of standard price. The
shared system prompt (resume + profile) is cache-controlled so every request
after the first reads it at ~0.1x.
"""
from __future__ import annotations

import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

import anthropic
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.messages.batch_create_params import Request

from .config import SETTINGS, load_profile, load_resume

SYSTEM = """You write job-application materials for one specific candidate.

<candidate_resume>
{resume}
</candidate_resume>

<positioning>
{positioning}
</positioning>

Rules that matter more than anything else:
- Every claim must trace to the resume above. Never invent a technology, an
  employer, a metric, or a date. If the posting asks for something the candidate
  doesn't have, pick the nearest real thing and say what it was, rather than
  implying the missing skill.
- Use the specific numbers that appear in the resume — dollar figures, accuracy
  percentages, hours saved, headcounts, rankings. Quote them exactly as written.
  Specificity is the whole advantage a tailored letter has over a generic one.
- No filler openings. Never write "I am writing to express my interest in" or
  "I was excited to see". Open with the single most relevant thing the candidate
  has actually done for this specific role.
- Plain, direct prose. No em-dash-heavy rhythm, no "passionate", no "leverage"
  as a verb, no "I believe I would be a great fit".
- The candidate is a {school} {degree} student graduating {graduation}.
  Write like a competent new grad, not like a VP.
- Sign anything that needs a signature as "{first_name}".
"""

USER = """Write application materials for this posting.

<posting>
Company: {company}
Title: {title}
Location: {location}
Source: {source}
URL: {url}

{description}
</posting>

Produce:
1. cover_letter — 180-260 words, 3 short paragraphs, addressed generically
   ("Hiring Team"). Paragraph 1: the strongest concrete match, with a number.
   Paragraph 2: a second distinct piece of evidence tied to a requirement in the
   posting. Paragraph 3: two sentences on why this company/team specifically,
   grounded in what the posting says, plus a plain close.
2. bullets — exactly 3 resume bullets rewritten to mirror this posting's
   vocabulary. Same facts and numbers as the resume, different emphasis.
3. why_match — one sentence, for the candidate's own triage. If the fit is weak,
   say so plainly; do not oversell.
4. email_subject — under 60 characters, specific, no "Application for".
5. email_body — a 90-130 word cold email to a hiring manager or engineer on this
   team. First line must reference something concrete about the role or company.
   One clear ask (a 15-minute conversation), signed with the candidate's first name.
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "cover_letter": {"type": "string"},
        "bullets": {"type": "array", "items": {"type": "string"}},
        "why_match": {"type": "string"},
        "email_subject": {"type": "string"},
        "email_body": {"type": "string"},
    },
    "required": ["cover_letter", "bullets", "why_match", "email_subject", "email_body"],
    "additionalProperties": False,
}


class NoCredentials(RuntimeError):
    pass


NO_CREDS_MSG = (
    "no Anthropic credentials found — set ANTHROPIC_API_KEY in .env "
    "(or run `ant auth login`). Sourcing and scoring still work; only letter "
    "and email generation is skipped."
)


def _client() -> anthropic.Anthropic:
    return anthropic.Anthropic()


def _as_no_credentials(e: Exception) -> Exception:
    """The SDK validates auth when a request is *built*, not when the client is
    constructed, and signals it with a bare TypeError. Convert that one case so
    callers get an actionable message instead of a stack trace.
    """
    if isinstance(e, TypeError) and "authentication method" in str(e):
        return NoCredentials(NO_CREDS_MSG)
    return e


def _system_blocks() -> list[dict]:
    """One cached block. Must be byte-identical across every request in a run,
    or the cache never hits — so nothing volatile goes in here.
    """
    p = load_profile()
    return [{
        "type": "text",
        "text": SYSTEM.format(
            resume=load_resume(),
            positioning=p["positioning"],
            school=p.get("school", "university"),
            degree=p.get("degree", "CS"),
            graduation=p.get("graduation", ""),
            first_name=p["name"].split()[0],
        ),
        "cache_control": {"type": "ephemeral"},
    }]


def _user_text(job: sqlite3.Row | dict) -> str:
    get = job.get if isinstance(job, dict) else (lambda k: job[k])
    return USER.format(
        company=get("company"), title=get("title"),
        location=get("location") or "not stated", source=get("source"),
        url=get("url"), description=(get("description") or "")[:9000],
    )


def _params(job) -> dict:
    return {
        "model": SETTINGS.model,
        "max_tokens": 4000,
        "system": _system_blocks(),
        "output_config": {
            "effort": SETTINGS.effort,
            "format": {"type": "json_schema", "schema": SCHEMA},
        },
        "messages": [{"role": "user", "content": _user_text(job)}],
    }


def _parse(message) -> dict | None:
    if getattr(message, "stop_reason", None) == "refusal":
        return None
    text = next((b.text for b in message.content if b.type == "text"), None)
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


# --------------------------------------------------------------------------
# Batch path (default) — 50% cheaper, right choice for a nightly cron.
# --------------------------------------------------------------------------

def generate_batch(jobs: list, *, poll_seconds: int = 30, timeout_minutes: int = 90) -> dict[str, dict]:
    if not jobs:
        return {}
    client = _client()
    requests = [
        Request(custom_id=j["id"], params=MessageCreateParamsNonStreaming(**_params(j)))
        for j in jobs
    ]
    try:
        batch = client.messages.batches.create(requests=requests)
    except TypeError as e:
        raise _as_no_credentials(e) from e
    print(f"  batch {batch.id} submitted with {len(requests)} requests")

    deadline = time.time() + timeout_minutes * 60
    while True:
        batch = client.messages.batches.retrieve(batch.id)
        if batch.processing_status == "ended":
            break
        if time.time() > deadline:
            print(f"  batch {batch.id} still running after {timeout_minutes}m — "
                  f"collect later with: python -m jobagent.cli collect-batch {batch.id}")
            return {}
        counts = batch.request_counts
        print(f"  ... {counts.succeeded} done / {counts.processing} processing")
        time.sleep(poll_seconds)

    return collect_batch(batch.id, client=client)


def collect_batch(batch_id: str, *, client: anthropic.Anthropic | None = None) -> dict[str, dict]:
    """Results arrive in arbitrary order — always key by custom_id."""
    client = client or _client()
    out: dict[str, dict] = {}
    for result in client.messages.batches.results(batch_id):
        if result.result.type != "succeeded":
            print(f"  ! {result.custom_id}: {result.result.type}")
            continue
        parsed = _parse(result.result.message)
        if parsed:
            out[result.custom_id] = parsed
    return out


# --------------------------------------------------------------------------
# Sync path — for `--now` runs and one-offs.
# --------------------------------------------------------------------------

def generate_sync(jobs: list, workers: int = 4) -> dict[str, dict]:
    if not jobs:
        return {}
    client = _client()

    # Probe auth once up front so a missing key surfaces as one clear line
    # instead of the same stack trace repeated per worker.
    try:
        client.messages.count_tokens(model=SETTINGS.model,
                                     messages=[{"role": "user", "content": "ping"}])
    except TypeError as e:
        raise _as_no_credentials(e) from e
    except anthropic.APIStatusError:
        pass  # auth resolved; a non-2xx here is not our problem to handle

    def one(job):
        try:
            msg = client.messages.create(**_params(job))
            return job["id"], _parse(msg)
        except anthropic.APIStatusError as e:
            print(f"  ! {job['company']} / {job['title']}: {e.status_code} {e.message}")
            return job["id"], None
        except anthropic.APIConnectionError:
            print(f"  ! {job['company']} / {job['title']}: connection error")
            return job["id"], None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return {jid: data for jid, data in pool.map(one, jobs) if data}
