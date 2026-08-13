# Operations Runbook

Day-to-day use, tuning, and what to do when something breaks.

---

## The daily loop

Nothing to start. launchd runs the pipeline at **05:30**; the queue server is
always up.

1. Open **<http://127.0.0.1:8765>** (bookmark it).
2. Work top-down. **Open & apply** opens the real posting.
3. Copy the cover letter and bullets from the collapsible sections.
4. Click **applied** or **skip** — saves to the database immediately.
5. For a faster path on Greenhouse/Lever/Ashby:
   ```bash
   python3 -m jobagent.cli apply          # top of queue
   python3 -m jobagent.cli apply <job_id> # a specific role
   ```

Expect **50–70 roles/day** under the strict 0–1 year rules, ~25 with letters.

---

## Command reference

| Command | Purpose |
|---|---|
| `run` | Full pipeline. `--now` (sync, no batch wait), `--no-email`, `--open` |
| `serve` | Live queue with write-back. `--port`, `--open` |
| `apply [id]` | Autofill a form, stop before submit. `--mark`, `--headless`, `--no-wait` |
| `rescore` | Re-apply scoring rules to stored jobs; can revive wrongly-closed ones |
| `queue` | Rebuild `out/queue.html`. `--min-score`, `--open` |
| `mark <status> <ids…>` | `applied` / `skipped` / `queued` / `new` / `closed` |
| `verify` | Probe board tokens. `--prune` removes only server-404s |
| `drafts` | Gmail drafts for queued roles with a contact |
| `collect-batch <id>` | Collect a batch that outlived its run |
| `stats` | Totals plus the last 7 runs |
| `contacts` | Create/inspect `data/contacts.csv` |

---

## Tuning

All in `.env`; no code changes needed.

| Var | Default | Raise it when | Lower it when |
|---|---|---|---|
| `JOBAGENT_MAX_YEARS` | 1 | queue is too thin (`2` roughly triples it) | — |
| `JOBAGENT_LETTERS` | 25 | you're applying faster than 25/day | cost matters |
| `JOBAGENT_MIN_SCORE` | 45 | too much noise | queue too thin |
| `JOBAGENT_DAILY_TARGET` | 150 | — | — |
| `JOBAGENT_EMAILS` | 15 | never above ~20 (Gmail limits) | — |
| `JOBAGENT_MAX_AGE_DAYS` | 21 | — | you want only fresh posts |
| `JOBAGENT_EFFORT` | medium | letters read flat | cost matters |
| `JOBAGENT_MODEL` | claude-opus-5 | — | `claude-sonnet-5` is ~40% cheaper |
| `JOBAGENT_VERIFY_DAYS` | 7 | — | — |
| `JOBAGENT_PORT` | 8765 | port conflict | — |

After changing scoring vars, apply them to what's already stored:

```bash
python3 -m jobagent.cli rescore
```

---

## Targeting: who you are

Three files drive every decision. Edit these, not the code.

**`profile/profile.json`** — target titles, skill keywords by category,
preferred and excluded locations, seniority markers. Adding a title here is the
single highest-leverage change; nothing enters the queue whose title doesn't
match `target_titles`.

**`profile/resume.md`** — ground truth. Every claim in every generated letter
must trace here. Keep it current; the model will not invent beyond it.

**`profile/answers.json`** — the answers autofill types into forms. Check
`requires_sponsorship` before your first application.

---

## Adding companies

`data/companies.json` is a list of `{name, ats, token}`. The token is the board
slug in the ATS URL:

| Vendor | Example URL | Token |
|---|---|---|
| greenhouse | `job-boards.greenhouse.io/**stripe**/jobs/123` | `stripe` |
| lever | `jobs.lever.co/**spotify**/abc-123` | `spotify` |
| ashby | `jobs.ashbyhq.com/**ramp**/abc-123` | `ramp` |
| workable | `apply.workable.com/**acme**/` | `acme` |

Then confirm it resolves:

```bash
python3 -m jobagent.cli verify | grep -i <token>
```

---

## Troubleshooting

**Queue is empty or tiny**
```bash
python3 -m jobagent.cli stats     # did the run happen?
tail -40 logs/$(date +%Y-%m-%d).log
```
Most common cause is `JOBAGENT_MAX_YEARS=1` doing its job. Try `2`, then
`rescore`. Next most common: board tokens went stale — run `verify`.

**No letters generated**
Look for `materials: skipped` in the log. Either credentials aren't resolving
(`.env` not loaded — `run_daily.sh` sources it, an interactive shell may not) or
the balance is empty. Test:
```bash
cd ~/jobagent && set -a && . ./.env && set +a
python3 -c "import anthropic; anthropic.Anthropic().models.list()"
```

**Queue page won't load**
```bash
launchctl list | grep jobagent          # server should show a PID
tail -20 logs/server.err.log
launchctl unload ~/Library/LaunchAgents/com.jobagent.server.plist
launchctl load   ~/Library/LaunchAgents/com.jobagent.server.plist
```

**Marks aren't saving**
You're on `file://`, not the server. Use <http://127.0.0.1:8765>.

**Autofill fills nothing**
Some career pages embed the form in an iframe; that's handled. Workday is not
supported. Check the "left for you" list — it reports every field it declined.
```bash
python3 -m jobagent.cli apply <id> --headless --no-wait   # diagnostic
```

**`CERTIFICATE_VERIFY_FAILED`**
```bash
python3 -m pip install --upgrade certifi
# or: /Applications/Python\ 3.13/Install\ Certificates.command
```

**A batch never finished**
```bash
python3 -m jobagent.cli collect-batch <batch_id>   # id is in the log
```

---

## Scheduling

```bash
launchctl list | grep jobagent    # both agents
launchctl unload ~/Library/LaunchAgents/com.jobagent.daily.plist         # pause daily
launchctl load   ~/Library/LaunchAgents/com.jobagent.daily.plist         # resume
```

To change the time, edit `StartCalendarInterval` in the plist, copy it to
`~/Library/LaunchAgents/`, then unload and reload.

If the Mac is asleep at 05:30 the run is skipped, not queued. Run it by hand or
enable a scheduled wake in System Settings → Battery → Schedule.

---

## Backup and restore

Everything that matters:

| Path | Contains | In git? |
|---|---|---|
| `data/jobs.db` | every posting, status, and generated letter | no |
| `data/contacts.csv` | your outreach list | no |
| `.env` | API keys | no, never |
| `profile/*` | targeting and answers | yes |

```bash
# back up local state
cp data/jobs.db ~/Dropbox/jobagent-$(date +%F).db

# inspect it directly
sqlite3 data/jobs.db "SELECT company, title, score, status FROM jobs
                      WHERE status='applied' ORDER BY applied_at DESC;"
```

Starting over is safe — `rm data/jobs.db` then `run`. You lose applied history,
not the ability to re-fetch.
