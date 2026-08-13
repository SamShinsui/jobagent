# Architecture

How the pipeline is put together, and why each piece is shaped the way it is.

---

## The shape of one run

```
                       ┌─────────────────────────────────────────┐
                       │ autoverify()   weekly, prunes dead boards│
                       └────────────────────┬────────────────────┘
                                            ▼
  data/companies.json ──► sources/*.fetch() ──► ~11,500 raw postings
   64 boards, 4 vendors    12 threads, stdlib HTTP + certifi TLS
                                            │
                                            ▼
                              match.score(job, profile)
                       hard filters ─┬─ title not in target set
                                     ├─ intern / PhD-only
                                     ├─ senior word or level number
                                     ├─ excludes new grads in prose
                                     ├─ 2+ years required
                                     ├─ senior prose w/o entry signal
                                     ├─ foreign location, no US signal
                                     ├─ stale (> 21 days)
                                     └─ clearance required
                                            │
                                     0-100 score
                                            ▼
                              db.upsert_jobs()   SQLite, deduped on
                                                 sha1(company|title|location)
                                            │
                                            ▼
                       generate.generate_batch()  top 25 by score
                       Message Batches API, 50% price, cached system prompt
                                            │
                                            ▼
                    ┌───────────────────────┴───────────────────────┐
                    ▼                                               ▼
        dashboard.render()                              gmail_drafts.create_draft()
        out/queue.html                                  compose scope, never sends
                    │
                    ▼
        server.serve()  127.0.0.1:8765, write-back on click
```

---

## Modules

| Module | Responsibility | Notable decision |
|---|---|---|
| `config.py` | Settings + env overrides | Every tunable is an env var with a default; no code edit needed to retune |
| `http.py` | HTTP for all sources | Stdlib only, so sources have no third-party dependency. Uses certifi because python.org macOS builds ship an empty trust store |
| `text.py` | HTML → plain text | Unescape *then* strip tags; Greenhouse double-escapes its bodies |
| `sources/*` | One module per board vendor | Each returns the same normalized dict; `id` is assigned downstream so the same role on two boards collapses to one row |
| `match.py` | Hard filters + 0-100 score | Pure rules, no LLM — it runs over ~11,500 postings a night and must be free and deterministic |
| `db.py` | SQLite schema and queries | Content-hash primary key makes re-fetching idempotent |
| `generate.py` | Cover letters, bullets, cold emails | Batches API by default; sync path for `--now` |
| `dashboard.py` | Self-contained `queue.html` | No external assets — CSP-safe, works offline, renders in light and dark |
| `server.py` | Loopback companion | Lets the page write back; binds `127.0.0.1` only |
| `autofill.py` | Playwright form fill | Signature matching, not per-vendor selectors |
| `gmail_drafts.py` | Draft creation | `gmail.compose` scope — structurally cannot send |
| `contacts.py` | Outreach list | Manual by design |
| `pipeline.py` | Orchestration | Each stage degrades independently |
| `cli.py` | Command surface | Thin; all logic lives in the modules |

---

## Why rules, not an LLM, for scoring

Scoring runs over every posting fetched — roughly 11,500 a night. At even a
tenth of a cent each that is $10+/day to answer a question a regex answers
correctly. The LLM is spent where judgment actually pays: writing 25 tailored
letters.

The tradeoff is real and visible. Rules cannot read *"this role is intended for
experienced engineers"* as easily as a model can — which is exactly how a senior
Databricks role reached the top of the queue once (see `DECISIONS.md`). The
answer was better rules, not a model in the hot path.

---

## Deduplication

`db.job_id()` hashes `company | title | location`, each normalized to lowercase
alphanumerics. Consequences:

- The same role listed on Greenhouse *and* Adzuna produces one row.
- Re-running the pipeline is idempotent — `INSERT OR IGNORE` means a posting
  seen yesterday is not re-inserted, so `first_seen` stays accurate.
- A genuinely reposted role with a changed title is treated as new, which is
  the desired behavior.

Within a single run, when two sources yield the same id, the higher-scoring
record wins — aggregator descriptions are often truncated, so the ATS version
usually carries the day.

---

## Scoring model

Hard filters run first and return `None` (drop). Only survivors are scored.

| Component | Range | Notes |
|---|---|---|
| Baseline | 30 | Survived every hard filter |
| Seniority fit | 8–22 | Entry title > entry prose > stated years > silence |
| Skill overlap | 0–30 | Per skill category, capped at 8 each so breadth beats repetition |
| Location | 0–12 | Philadelphia > remote > preferred region |
| Freshness | 0–8 | ≤3 days scores highest |
| Domain | 0–6 | Energy/utility/health overlap with the co-op experience |

Capped at 100. `JOBAGENT_MIN_SCORE` (default 45) is the queue threshold.

**All keyword matching is word-boundary anchored.** This is not stylistic: plain
substring matching made `c` and `r` match inside every word containing those
letters, and made `city` match inside `ethnicity`.

---

## Cost model

| Stage | Cost |
|---|---|
| Fetching 11,500 postings | $0 — public APIs, no keys |
| Scoring, dedupe, storage | $0 — local rules |
| Dashboard, server, autofill | $0 |
| **25 cover letters/day** | **~$0.02–0.04 each** |

Two multipliers apply to the only paid stage:

- **Batches API** — the nightly run is latency-insensitive, so it goes through
  `messages.batches` at 50% of standard price.
- **Prompt caching** — the system prompt (resume + positioning, ~1,500 tokens)
  is identical across every request in a run and carries `cache_control`, so
  every letter after the first reads it at ~0.1×.

---

## Failure isolation

A nightly job that dies on a transient failure is worse than useless. Every
stage degrades rather than aborts:

| Failure | Behavior |
|---|---|
| One board 404s or times out | That board is skipped; the other 63 proceed |
| A posting has malformed fields | That posting is skipped |
| No Anthropic credentials | Queue is still built and ranked, without letters |
| Anthropic API error | Same — letters skipped, queue intact |
| Batch outlives the run | Batch id printed; `collect-batch` picks it up later |
| Gmail not configured | Drafts skipped, everything else proceeds |
| Network down during `verify` | Nothing is pruned — only server 404s count as dead |

That last row exists because the first `verify --prune` run deleted all 126
companies when a TLS misconfiguration made every board look dead.

---

## Security boundaries

| Surface | Constraint |
|---|---|
| Gmail | `gmail.compose` scope — can create drafts; cannot send, read, or delete |
| Queue server | Binds `127.0.0.1` only; verified refused from the LAN |
| Autofill | Never clicks submit; never ticks a checkbox |
| Vault of secrets | `.env` and OAuth tokens are gitignored; token file is `chmod 600` |
| ATS credentials | None — every source API is public and unauthenticated |

---

## What is deliberately absent

- **Auto-submit.** Bot-defended and against the job boards' terms; the realistic
  outcome is a restricted account and malformed applications.
- **LinkedIn/Indeed scraping.** Actively blocked, and forbidden by their terms.
- **Automated contact discovery.** Pattern-guessed addresses bounce, which
  damages deliverability for the emails that would have landed.
- **Workday support in autofill.** Its apply flow is account-gated and
  multi-step; a reliable implementation is a project of its own.
