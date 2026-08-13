# jobagent

A daily pipeline that finds, ranks, and writes application materials for
entry-level Data Science / Data Analyst / Data Engineer / MLE / SWE roles —
then hands you a review queue where each application is one click plus a paste.

It automates everything up to the submit button, and deliberately stops there.
[Why](docs/DECISIONS.md#everything-up-to-the-submit-button-and-not-past-it).

```
64 ATS boards  ──►  ~11,500 postings  ──►  ~57 that fit  ──►  25 with letters
   free, public APIs      rules-based scoring       Claude, batched
```

Measured on a real run: **11,473 postings** fetched from **64 live boards**,
**57** surviving the strict 0–1 year filters. Top of the queue looked like
*Machine Learning Engineer – New Grad 2026*, *2026 Early Career Software
Engineer*, *Software Engineer, Data Engineering*.

---

## What it does

- **Sources** from Greenhouse, Lever, Ashby, and Workable public APIs, plus
  optional Adzuna and USAJOBS. No scraping, no ToS problems, no keys required.
- **Filters hard** — target titles only, no interns, no seniority words or level
  numbers, no roles demanding 2+ years, no roles whose text rules out new grads,
  US-eligible locations, nothing stale or clearance-gated.
- **Scores 0–100** against your resume: seniority fit, skill overlap by
  category, location, freshness, industry overlap.
- **Writes** a tailored cover letter, three rewritten resume bullets, and a cold
  email per role — every claim traceable to your resume, no invented metrics.
- **Serves** a live queue at `127.0.0.1:8765` where marking a job applied saves
  instantly.
- **Fills forms** via Playwright on Greenhouse/Lever/Ashby, stopping before
  submit.
- **Drafts** cold emails into Gmail with a scope that structurally cannot send.
- **Runs itself** at 05:30 daily via launchd, and prunes dead job boards weekly.

## What it does not do

Auto-submit applications, scrape LinkedIn or Indeed, guess email addresses, or
send anything on your behalf. Each of those is a deliberate call with a reason —
see [DECISIONS.md](docs/DECISIONS.md).

---

## Setup

```bash
git clone https://github.com/SamShinsui/jobagent.git && cd jobagent
python3 -m pip install -r requirements.txt
python3 -m playwright install chromium        # optional, for form autofill

cp .env.example .env                          # add ANTHROPIC_API_KEY
cp profile/profile.example.json profile/profile.json
cp profile/answers.example.json profile/answers.json
cp profile/resume.example.md    profile/resume.md
cp /path/to/your/resume.pdf     profile/resume.pdf
python3 -m jobagent.cli verify --prune        # drop boards that 404
```

Now make those yours — they drive every decision, and are gitignored so your
details never get committed:

| File | Contains |
|---|---|
| `profile/profile.json` | target titles, skills, locations, seniority markers |
| `profile/resume.md` | ground truth — every generated claim traces here |
| `profile/answers.json` | answers autofill types into forms. **Check `requires_sponsorship`** |
| `profile/resume.pdf` | the file uploaded to application forms |

First run, and read the output before trusting it:

```bash
python3 -m jobagent.cli run --now --no-email
```

## Scheduling

```bash
./scripts/install_launchd.sh          # substitutes your paths, loads both agents
./scripts/install_launchd.sh --uninstall
```

Pipeline at 05:30 daily; queue server always up. After that there is nothing to
run — open **<http://127.0.0.1:8765>** and work the list.

---

## Commands

| Command | Purpose |
|---|---|
| `run` | Full pipeline. `--now`, `--no-email`, `--open` |
| `serve` | Live queue with write-back. `--port`, `--open` |
| `apply [id]` | Autofill a form, stop before submit |
| `rescore` | Re-apply rules to stored jobs; can revive wrongly-closed ones |
| `queue` | Rebuild `out/queue.html` |
| `mark <status> <ids…>` | `applied` / `skipped` / `queued` / `closed` |
| `verify` | Probe board tokens; `--prune` removes only server-404s |
| `drafts` | Gmail drafts for roles with a contact on file |
| `collect-batch <id>` | Collect a batch that outlived its run |
| `stats` | Totals plus the last 7 runs |

Full runbook: [docs/OPERATIONS.md](docs/OPERATIONS.md).

---

## Tuning

Every knob is an env var in `.env`. The two that matter most:

| Var | Default | Effect |
|---|---|---|
| `JOBAGENT_MAX_YEARS` | `1` | Strictly 0–1 year roles. `2` roughly triples the queue |
| `JOBAGENT_LETTERS` | `25` | Cover letters per day — **the only real cost** |

After changing either, run `python3 -m jobagent.cli rescore`.

**Cost:** sourcing, scoring, dedupe, dashboard, and autofill are free. Letters
run ~$0.02–0.04 each through the Batches API with a cached system prompt, so 25
a day lands near **$15–30/month**.

---

## Form autofill

```bash
python3 -m jobagent.cli apply         # top of the queue
```

Opens a real browser, uploads your resume, fills what it recognizes, and stops.
It prints exactly what it filled and what it left, so nothing is silently wrong.

| ATS | Result on live forms |
|---|---|
| Greenhouse (incl. iframe-embedded) | 21 fields + resume |
| Lever | 6 fields + resume |
| Ashby | 4 fields + resume; custom questions are UUID-named with no readable label |
| Workday | not supported — account-gated multi-step flow |

**Checkboxes are never ticked automatically** — a wrong guess can accept
marketing consent or a legal attestation on your behalf. Free-text questions are
left alone too; that's the part worth your own words.

---

## Documentation

| Doc | Contents |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Module map, scoring model, cost model, failure isolation, security boundaries |
| [OPERATIONS.md](docs/OPERATIONS.md) | Daily loop, tuning, adding companies, troubleshooting, backup |
| [DECISIONS.md](docs/DECISIONS.md) | Why the design is what it is, and the 11 bugs live testing found |

The bug log is worth reading before modifying the matchers. Several were cases
where a keyword matched without its context and inverted the answer — `"city"`
inside `"ethnicity"`, or `"entry-level"` inside *"not intended for … entry-level
applicants."*

---

## Layout

```
jobagent/
  config.py       settings + env overrides
  db.py           SQLite schema and queries
  http.py         stdlib HTTP, certifi TLS, dead-endpoint detection
  text.py         HTML → text (handles Greenhouse's double-escaping)
  match.py        hard filters and the 0-100 scorer
  generate.py     Claude API, batch + sync
  autofill.py     Playwright form fill
  server.py       loopback queue server
  dashboard.py    self-contained queue.html
  gmail_drafts.py compose-scope drafts
  contacts.py     contacts.csv loader
  pipeline.py     nightly orchestration
  cli.py          command line
  sources/        greenhouse, lever, ashby, workable, adzuna, usajobs
data/             companies.json, contacts.csv, jobs.db  (last two gitignored)
profile/          profile.json, resume.md, answers.json, resume.pdf
docs/             architecture, operations, decisions
scripts/          launchd templates + installer
```

---

## Privacy

Nothing personal is in this repository. `.env`, `data/jobs.db`,
`data/contacts.csv`, Gmail tokens, the Playwright browser profile, and your
whole `profile/` directory are gitignored — only the `*.example.*` templates
ship. Your resume, phone number, email, and API key never leave your machine.

If you fork this, keep it that way: `profile/profile.json`, `answers.json`,
`resume.md`, and `resume.pdf` are all in `.gitignore` for a reason.

## License

Personal project. Use it, fork it, no warranty.
