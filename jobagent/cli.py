"""Command line interface.

  python -m jobagent.cli run              # the nightly pipeline
  python -m jobagent.cli run --now        # same, but sync generation (no batch wait)
  python -m jobagent.cli verify           # prune dead board tokens
  python -m jobagent.cli queue            # rebuild queue.html from the DB
  python -m jobagent.cli mark applied <id> [...]
  python -m jobagent.cli drafts           # Gmail drafts only
  python -m jobagent.cli collect-batch <batch_id>
  python -m jobagent.cli stats
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from . import contacts, dashboard, db, generate, pipeline
from .config import SETTINGS
from .http import DeadEndpoint, FetchError
from .sources import ATS_MODULES


def cmd_run(args) -> int:
    path = pipeline.run(use_batch=not args.now, do_email=not args.no_email)
    if args.open:
        subprocess.run(["open", path], check=False)
    return 0


def cmd_verify(args) -> int:
    """Probe every board token and report which are real.

    Only tokens the server explicitly rejected (404/401/403) count as dead.
    A TLS failure, timeout, or DNS error means *we* couldn't reach the board —
    pruning on that would delete the whole list the first time the wifi drops.
    """
    companies = pipeline.load_companies()
    if not companies:
        print("companies.json is empty — restore it before verifying.")
        return 1

    def probe(c):
        mod = ATS_MODULES.get(c["ats"])
        if mod is None:
            return c, None, "unknown ats", True
        try:
            return c, len(mod.fetch(c["token"], c["name"])), None, False
        except DeadEndpoint as e:
            return c, None, str(e), True
        except FetchError as e:
            return c, None, str(e), False
        except Exception as e:  # noqa: BLE001
            return c, None, repr(e)[:90], False

    live, dead, unreachable = [], [], []
    with ThreadPoolExecutor(max_workers=SETTINGS.fetch_workers) as pool:
        for c, n, err, is_dead in pool.map(probe, companies):
            label = f"{c['ats']:<11} {c['token']:<28}"
            if n is not None:
                live.append(c)
                print(f"  ok     {label} {n} postings")
            elif is_dead:
                dead.append(c)
                print(f"  DEAD   {label} {err}")
            else:
                unreachable.append(c)
                print(f"  unrch  {label} {err}")

    print(f"\n{len(live)} live · {len(dead)} dead · {len(unreachable)} unreachable")
    if unreachable:
        print("Unreachable boards are kept — retry when the network settles.")
    if not dead:
        return 0
    if not args.prune:
        if not sys.stdin.isatty():
            print("Re-run with --prune to remove them.")
            return 0
        if input(f"remove {len(dead)} dead token(s) from companies.json? [y/N] ").lower() != "y":
            return 0
    if True:
        keep = live + unreachable
        with open(pipeline.COMPANIES_JSON, "w", encoding="utf-8") as f:
            json.dump(keep, f, indent=2)
            f.write("\n")
        print(f"wrote {len(keep)} companies")
    return 0


def cmd_queue(args) -> int:
    db.init()
    rows = db.queue(args.min_score if args.min_score is not None else SETTINGS.min_score)
    path = dashboard.render(rows, db.stats())
    print(path)
    if args.open:
        subprocess.run(["open", path], check=False)
    return 0


def cmd_mark(args) -> int:
    db.init()
    for jid in args.ids:
        db.set_status(jid, args.status)
    print(f"marked {len(args.ids)} job(s) as {args.status}")
    return 0


def cmd_drafts(args) -> int:
    db.init()
    pipeline.draft_emails()
    return 0


def cmd_collect(args) -> int:
    db.init()
    results = generate.collect_batch(args.batch_id)
    for jid, data in results.items():
        db.save_materials(jid, data)
    print(f"saved materials for {len(results)} jobs")
    rows = db.queue(SETTINGS.min_score)
    print(dashboard.render(rows, db.stats()))
    return 0


def cmd_rescore(args) -> int:
    db.init()
    pipeline.rescore()
    rows = db.queue(SETTINGS.min_score)
    print(dashboard.render(rows, db.stats()))
    return 0


def cmd_apply(args) -> int:
    """Open a posting with the form pre-filled. Never submits."""
    from . import autofill

    db.init()
    if args.job_id:
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (args.job_id,)).fetchone()
        if row is None:
            print(f"no job with id {args.job_id}")
            return 1
    else:
        rows = db.queue(SETTINGS.min_score, limit=1)
        if not rows:
            print("queue is empty")
            return 1
        row = rows[0]

    if not SETTINGS.resume_pdf.exists():
        print(f"note: {SETTINGS.resume_pdf} not found — the form will be filled "
              f"but no resume uploaded.\n      Drop your PDF there to fix that.\n")

    print(f"\n  {row['title']}\n  {row['company']} · {row['location'] or 'n/a'}\n  {row['url']}\n")
    try:
        result = autofill.apply_to(row["url"], headed=not args.headless,
                                   keep_open=not args.no_wait)
    except autofill.PlaywrightMissing as e:
        print(e)
        return 1

    print(f"\n  resume uploaded: {'yes' if result.resume_uploaded else 'no'}")
    print(f"  filled {len(result.filled)} field(s):")
    for f in result.filled:
        print(f"    ✓ {f}")
    if result.skipped:
        print(f"  left for you ({len(result.skipped)}):")
        for s in result.skipped[:15]:
            print(f"    · {s}")
        if len(result.skipped) > 15:
            print(f"    · …and {len(result.skipped) - 15} more")
    if result.error:
        print(f"  error: {result.error}")

    if args.mark:
        db.set_status(row["id"], "applied")
        print(f"\n  marked applied: {row['id']}")
    else:
        print(f"\n  when submitted:  python3 -m jobagent.cli mark applied {row['id']}")
    return 0


def cmd_serve(args) -> int:
    from . import server
    server.serve(args.port, open_browser=args.open)
    return 0


def cmd_stats(args) -> int:
    db.init()
    s = db.stats()
    print(f"tracked {s['total']} · applied {s['applied']} · "
          f"pending {s['pending']} · skipped {s['skipped']}")
    with db.connect() as conn:
        for r in conn.execute(
            "SELECT started_at, seen, new_jobs, letters, drafts FROM runs "
            "ORDER BY id DESC LIMIT 7"
        ):
            print(f"  {r['started_at']}  seen={r['seen']:<6} new={r['new_jobs']:<5} "
                  f"letters={r['letters']:<4} drafts={r['drafts']}")
    return 0


def cmd_contacts(args) -> int:
    path = contacts.ensure_file()
    idx = contacts.load()
    print(f"{path}: {sum(len(v) for v in idx.values())} contacts across {len(idx)} companies")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="jobagent", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="fetch, score, draft, render")
    r.add_argument("--now", action="store_true",
                   help="generate synchronously instead of via the Batches API")
    r.add_argument("--no-email", action="store_true", help="skip Gmail drafts")
    r.add_argument("--open", action="store_true", help="open the queue when done")
    r.set_defaults(func=cmd_run)

    v = sub.add_parser("verify", help="probe board tokens and prune dead ones")
    v.add_argument("--prune", action="store_true", help="prune without asking")
    v.set_defaults(func=cmd_verify)

    q = sub.add_parser("queue", help="rebuild queue.html")
    q.add_argument("--min-score", type=int, default=None)
    q.add_argument("--open", action="store_true")
    q.set_defaults(func=cmd_queue)

    m = sub.add_parser("mark", help="set job status")
    m.add_argument("status", choices=["applied", "skipped", "queued", "new", "closed"])
    m.add_argument("ids", nargs="+")
    m.set_defaults(func=cmd_mark)

    d = sub.add_parser("drafts", help="create Gmail drafts for queued roles")
    d.set_defaults(func=cmd_drafts)

    c = sub.add_parser("collect-batch", help="collect a batch left running")
    c.add_argument("batch_id")
    c.set_defaults(func=cmd_collect)

    sub.add_parser("rescore", help="re-apply scoring rules to already-stored jobs"
                   ).set_defaults(func=cmd_rescore)

    a = sub.add_parser("apply", help="open a posting with the form pre-filled (never submits)")
    a.add_argument("job_id", nargs="?", help="defaults to the top of the queue")
    a.add_argument("--mark", action="store_true", help="mark applied without asking")
    a.add_argument("--headless", action="store_true", help="no visible browser (debugging only)")
    a.add_argument("--no-wait", action="store_true", help="close the browser immediately")
    a.set_defaults(func=cmd_apply)

    s = sub.add_parser("serve", help="serve the queue on localhost so marks save automatically")
    s.add_argument("--port", type=int, default=None)
    s.add_argument("--open", action="store_true")
    s.set_defaults(func=cmd_serve)

    sub.add_parser("stats", help="show progress").set_defaults(func=cmd_stats)
    sub.add_parser("contacts", help="create/inspect contacts.csv").set_defaults(func=cmd_contacts)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
