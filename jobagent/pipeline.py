"""The nightly pipeline: fetch -> score -> store -> draft -> render."""
from __future__ import annotations

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import anthropic

from . import contacts, dashboard, db, generate, match
from .config import DATA_DIR, SETTINGS, load_profile
from .http import DeadEndpoint, FetchError
from .sources import ATS_MODULES, adzuna, usajobs

COMPANIES_JSON = DATA_DIR / "companies.json"


def load_companies() -> list[dict]:
    with open(COMPANIES_JSON, encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------

def fetch_all(companies: list[dict] | None = None, *, verbose: bool = True) -> tuple[list[dict], dict]:
    companies = companies if companies is not None else load_companies()
    postings: list[dict] = []
    errors: Counter = Counter()

    def one(c: dict):
        mod = ATS_MODULES.get(c["ats"])
        if mod is None:
            raise FetchError(f"unknown ats {c['ats']}")
        return mod.fetch(c["token"], c["name"])

    with ThreadPoolExecutor(max_workers=SETTINGS.fetch_workers) as pool:
        futures = {pool.submit(one, c): c for c in companies}
        for fut in as_completed(futures):
            c = futures[fut]
            try:
                postings.extend(fut.result())
            except FetchError as e:
                errors[f"{c['ats']}:{c['token']}"] = str(e)
            except Exception as e:  # noqa: BLE001 - one bad board must not kill the run
                errors[f"{c['ats']}:{c['token']}"] = repr(e)

    if verbose:
        print(f"  ATS boards: {len(postings)} postings from "
              f"{len(companies) - len(errors)}/{len(companies)} boards")

    for name, mod in (("adzuna", adzuna), ("usajobs", usajobs)):
        if not mod.available():
            if verbose:
                print(f"  {name}: skipped (no API key set)")
            continue
        try:
            got = mod.fetch()
            postings.extend(got)
            if verbose:
                print(f"  {name}: {len(got)} postings")
        except FetchError as e:
            errors[name] = str(e)
            if verbose:
                print(f"  {name}: {e}")

    return postings, dict(errors)


def score_and_store(postings: list[dict], *, verbose: bool = True) -> tuple[int, int]:
    profile = load_profile()
    scored: dict[str, dict] = {}

    for p in postings:
        try:
            result = match.score(p, profile, SETTINGS.max_age_days, SETTINGS.max_years)
        except Exception:  # noqa: BLE001 - a malformed posting is not fatal
            continue
        if result is None:
            continue
        pts, reasons = result
        if pts < SETTINGS.min_score:
            continue
        jid = db.job_id(p["company"], p["title"], p.get("location"))
        # Same role from two boards: keep the higher-scoring record.
        if jid in scored and scored[jid]["score"] >= pts:
            continue
        scored[jid] = {**p, "id": jid, "score": pts, "score_reasons": reasons}

    ranked = sorted(scored.values(), key=lambda r: -r["score"])[: SETTINGS.daily_target]
    new = db.upsert_jobs(ranked)
    if verbose:
        print(f"  scored: {len(scored)} passed filters, kept top {len(ranked)}, {new} new")
    return len(ranked), new


def rescore(*, verbose: bool = True) -> tuple[int, int]:
    """Re-run scoring over everything already stored.

    Used after changing the filters so the existing queue reflects the new
    rules instead of only future fetches. Postings that no longer pass are
    closed rather than deleted, so they can't be re-added by tomorrow's run.
    """
    profile = load_profile()
    kept = dropped = revived = 0
    # 'closed' is included so a rule *correction* can bring back something an
    # earlier, buggier pass wrongly dropped. 'applied' and 'skipped' are your
    # decisions, not the scorer's, and are never touched.
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status IN ('new','queued','closed')").fetchall()

    for r in rows:
        job = {"title": r["title"], "location": r["location"],
               "description": r["description"], "posted_at": r["posted_at"],
               "company": r["company"]}
        result = match.score(job, profile, SETTINGS.max_age_days, SETTINGS.max_years)

        if result is None or result[0] < SETTINGS.min_score:
            if r["status"] != "closed":
                db.set_status(r["id"], "closed", notes="filtered out by tightened rules")
                dropped += 1
                if verbose and dropped <= 10:
                    print(f"    drop    {r['score']:>3} ✗  {r['company'][:16]:<18} {r['title'][:42]}")
            continue

        db.update_score(r["id"], result[0], result[1])
        if r["status"] == "closed":
            db.set_status(r["id"], "new", notes="restored by corrected rules")
            revived += 1
            if verbose and revived <= 10:
                print(f"    revive  {result[0]:>3} ✓  {r['company'][:16]:<18} {r['title'][:42]}")
        kept += 1

    if verbose:
        print(f"  rescored: {kept} in queue, {dropped} dropped, {revived} restored")
    return kept, dropped


def draft_materials(*, use_batch: bool = True, verbose: bool = True) -> int:
    jobs = db.jobs_needing_materials(SETTINGS.letters_per_day, SETTINGS.min_score)
    if not jobs:
        if verbose:
            print("  materials: nothing pending")
        return 0
    if verbose:
        print(f"  materials: generating for {len(jobs)} roles "
              f"({'batch' if use_batch else 'sync'})")
    try:
        results = generate.generate_batch(jobs) if use_batch else generate.generate_sync(jobs)
    except generate.NoCredentials as e:
        # A ranked queue with no letters still beats no queue at all.
        print(f"  materials: skipped — {e}")
        return 0
    except anthropic.APIStatusError as e:
        print(f"  materials: skipped — API error {e.status_code}: {e.message}")
        return 0
    for jid, data in results.items():
        db.save_materials(jid, data)
    if verbose:
        print(f"  materials: {len(results)} written")
    return len(results)


def draft_emails(*, verbose: bool = True) -> int:
    """Create Gmail drafts for queued roles that have a contact on file."""
    from .gmail_drafts import GmailUnavailable, create_draft, open_service

    index = contacts.load()
    if not index:
        if verbose:
            print("  outreach: data/contacts.csv is empty — nothing to draft")
        return 0

    rows = [r for r in db.queue(SETTINGS.min_score, limit=200)
            if r["email_body"] and contacts.for_company(r["company"], index)]
    rows = rows[: SETTINGS.emails_per_day]
    if not rows:
        if verbose:
            print("  outreach: no queued roles matched a contact")
        return 0

    try:
        service = open_service()
    except GmailUnavailable as e:
        if verbose:
            print(f"  outreach: {e}")
        return 0

    made = 0
    for r in rows:
        for person in contacts.for_company(r["company"], index)[:1]:  # one per company
            greeting = f"Hi {person['name'].split()[0]}," if person["name"] else "Hi,"
            body = f"{greeting}\n\n{r['email_body']}"
            try:
                draft_id = create_draft(person["email"], r["email_subject"], body,
                                        service=service)
            except Exception as e:  # noqa: BLE001
                if verbose:
                    print(f"  ! draft failed for {person['email']}: {e}")
                continue
            db.record_outreach(r["id"], person["email"], r["email_subject"], body, draft_id)
            made += 1
    if verbose:
        print(f"  outreach: {made} Gmail drafts created (not sent)")
    return made


# --------------------------------------------------------------------------

def autoverify(*, verbose: bool = True) -> None:
    """Drop board tokens that have started 404ing.

    Companies migrate ATS providers and rename boards without warning; without
    this the list silently rots. Only runs weekly, and only removes tokens the
    server explicitly rejected — never ones that merely failed to load.
    """
    stamp = DATA_DIR / ".last_verify"
    if stamp.exists():
        age = (datetime.now(timezone.utc)
               - datetime.fromisoformat(stamp.read_text().strip())).days
        if age < SETTINGS.verify_every_days:
            return

    companies = load_companies()
    live: list[dict] = []
    dead = 0

    def probe(c):
        mod = ATS_MODULES.get(c["ats"])
        if mod is None:
            return c, False
        try:
            mod.fetch(c["token"], c["name"])
            return c, True
        except DeadEndpoint:
            return c, False
        except Exception:  # noqa: BLE001 - unreachable != dead; keep it
            return c, True

    with ThreadPoolExecutor(max_workers=SETTINGS.fetch_workers) as pool:
        for c, ok in pool.map(probe, companies):
            if ok:
                live.append(c)
            else:
                dead += 1

    if dead:
        with open(COMPANIES_JSON, "w", encoding="utf-8") as f:
            json.dump(live, f, indent=2)
            f.write("\n")
    stamp.write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")
    if verbose:
        print(f"  board check: {len(live)} live, {dead} removed")


def run(*, use_batch: bool = True, do_email: bool = True, verbose: bool = True) -> str:
    db.init()
    run_id = db.start_run()

    print("fetching…")
    autoverify(verbose=verbose)
    postings, errors = fetch_all(verbose=verbose)

    print("scoring…")
    kept, new = score_and_store(postings, verbose=verbose)

    print("drafting…")
    letters = draft_materials(use_batch=use_batch, verbose=verbose)

    drafts = draft_emails(verbose=verbose) if do_email else 0

    rows = db.queue(SETTINGS.min_score)
    path = dashboard.render(rows, db.stats())
    db.finish_run(run_id, seen=len(postings), new_jobs=new, letters=letters,
                  drafts=drafts, detail={"kept": kept, "errors": errors})

    print(f"\nqueue: {path}")
    return path
