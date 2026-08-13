# Decisions and Bugs

Why the system is shaped the way it is, and the bugs that shaped it. Every bug
below was found by running against live APIs and forms, not by inspection —
which is the point of the entry.

---

## Design decisions

### Everything up to the submit button, and not past it

The original ask was to auto-submit ~150 applications a day. That was not built.
Workday, Greenhouse, and LinkedIn defend their apply flows with captcha and
device fingerprinting, and automated submission violates their terms. The
realistic outcome is a restricted account and a pile of malformed applications
sent under your name.

What *is* automated is everything before submit — sourcing, ranking, letters,
bullets, emails, form fill — which is where the time actually goes. A human
clicking through a pre-filled form does 40–60/hour; a bot does zero that survive.

### Cold email capped at ~15/day, contacts entered by hand

Gmail's practical ceiling for a personal account is well under 150/day, and
sustained cold volume gets the address filtered — including for the recruiters
who would have replied. Automated address discovery was also rejected: scraping
LinkedIn violates their terms, and pattern-guessing addresses bounces, which
damages deliverability for every later email. Ten real people beat a hundred
guesses.

### ATS APIs instead of job-board scraping

Greenhouse, Lever, Ashby, and Workable publish unauthenticated JSON endpoints.
They give the canonical posting with a direct apply link — better data than a
scraper would get, no ToS problem, no blocking. LinkedIn and Indeed were left
out for the opposite reasons.

### Rules for scoring, an LLM for writing

Scoring touches ~11,500 postings a night; letters touch 25. Spending model
tokens on the first would cost more than the second by an order of magnitude and
answer a question a regex answers correctly. See `ARCHITECTURE.md` for the cost
math.

### Batches API for the nightly run

The run is latency-insensitive by construction — it happens at 05:30 and is read
at 08:00. That makes the 50% batch discount free money. The sync path exists only
for `--now`.

### The queue server exists to delete a step

The first version wrote `queue.html` to disk. A `file://` page cannot write to
SQLite, so marking a job applied meant copying a CLI command and pasting it into
a terminal. That step gets skipped in practice, and a tracker nobody updates is
worse than no tracker. A 90-line loopback server removed it.

---

## Bugs found in testing

### 1. `verify --prune` deleted the entire company list

**Symptom:** all 126 boards reported dead; the prune wrote an empty
`companies.json`.

**Cause:** two independent problems. The python.org macOS build ships an empty
TLS trust store, so every HTTPS request failed with `CERTIFICATE_VERIFY_FAILED`.
And the pruning logic treated *any* exception as "this board doesn't exist."

**Fix:** certifi provides the CA bundle. More importantly, `DeadEndpoint` was
split out from `FetchError` — only an HTTP 404/401/403, where the server
affirmatively said the board isn't there, marks a token dead. A timeout, DNS
failure, or TLS error now leaves the list untouched.

**Lesson:** "I couldn't reach it" and "it doesn't exist" are different facts. A
destructive action must key on the second.

### 2. Single-character skills matched inside words

**Symptom:** every posting scored high on skills.

**Cause:** `"c" in blob` and `"r" in blob` are true for almost any English text.

**Fix:** word-boundary matching, with boundaries applied only on sides that
start or end with a word character so `c++`, `.net`, and `ci/cd` still match.

### 3. Greenhouse HTML leaked into prompts

**Symptom:** descriptions sent to the model began `<p>MongoDB is building...`.

**Cause:** Greenhouse returns its body HTML-*escaped*. Tags were being stripped
before unescaping, so `&lt;p&gt;` survived the strip and then decoded into a
literal `<p>`.

**Fix:** `text.strip_html()` — unescape (twice, for nested entities), then strip,
then normalize whitespace. All four ATS parsers share it.

### 4. Foreign remote roles and numeric seniority

**Symptom:** "Remote - Spain", "Remote - India", and "Software Engineer 3" in a
US entry-level queue.

**Cause:** the location filter had an escape hatch for anything containing
"remote". Level numbers in titles matched no seniority word.

**Fix:** foreign locations are excluded even when remote, unless a US signal
appears too (so "United States; Canada" survives). `SENIOR_NUM` catches level
numbers ≥3, ignoring 4-digit years so "2026 New Grad" isn't misread.

### 5. Autofill answered work authorization with "United States"

**Symptom:** the question *"Are you legally authorized to work in the country in
which the position is located?"* was filled with `United States`.

**Cause:** first-match-wins rules with the `country` rule ahead of the
authorization rule. The question's own text contains the word "country".

**Fix:** screening and EEO rules moved ahead of location and education rules,
which are the most generic. Ordering is now load-bearing and commented as such.

### 6. Autofill answered "Are you Hispanic/Latino?" with "Philadelphia"

**Cause:** `"city"` is a substring of `"ethnicity"` — the same class of bug as #2,
in a different file.

**Fix:** word-boundary needle matching in the autofill matcher too, covered by a
13-case unit test.

### 7. Autofill ticked an unlabeled checkbox

**Symptom:** a checkbox with no readable label was checked on a live form.

**Cause:** checkboxes were treated like any other control.

**Fix:** `CHECKBOX_SAFE` is empty and checked against explicitly — no checkbox is
ever ticked automatically. A wrong guess there can accept marketing consent or a
legal attestation on your behalf. Radio buttons only get clicked when the
button's *own* text matches the intended answer, so Yes/No pairs can't invert.

### 8. Forms in iframes filled nothing

**Symptom:** Databricks' posting filled 0 fields.

**Cause:** the form lives in a `greenhouse.io/embed/job_app` iframe with 41
controls while the host page has none. Only the main frame was scanned.

**Fix:** `form_frames()` ranks every non-captcha frame by control count and fills
the richest first. Lever additionally keeps its form on a separate `/apply` URL,
so `apply_urls()` retries the conventional path when the listing has no fields.

### 9. A senior role ranked #1 because of the sentence excluding new grads

**Symptom:** "AI Engineer - FDE" at Databricks scored 93 — the top of the queue —
while the generated `why_match` correctly called it a stretch.

**Cause:** the posting reads *"It is **not** intended for internship, new
graduate, or entry-level applicants."* The entry-detector matched the phrase
`entry-level` inside its own negation and awarded +18. Its seniority is stated as
*"intended for experienced engineers"* and *"Extensive years of hands-on industry
experience"* — neither matching the year-count regex.

**Fix:** `EXCLUDES_ENTRY` is checked first and unconditionally, before any
welcome signal. `SENIOR_PROSE` was broadened to cover prose seniority.

**Lesson:** a keyword without its context can invert the answer. The LLM caught
what the rules missed, which is a useful signal — but the fix belonged in the
rules, not in the hot path.

### 10. "3 months – 2 years" was read as "2 years"

**Symptom:** Anduril's *2026 Early Career Software Engineer* — exactly the target
role — was dropped by the strict filter.

**Cause:** the posting says *"3 months - 2 years of technical experience"*. The
year regex only captured the number adjacent to "years", i.e. the upper bound.

**Fix:** `YEAR_RANGE` parses both ends and takes the lower bound, treating a
months-denominated lower bound as zero years.

**Lesson:** a tightened filter needs its false-negative case tested as carefully
as its false-positive case. This one was only caught by reading which roles
disappeared.

### 11. Missing credentials aborted the whole run

**Symptom:** no API key produced a `TypeError` stack trace and no queue.

**Cause:** the SDK validates auth when a request is *built*, not when the client
is constructed, so a guard around the constructor never fired.

**Fix:** the guard moved to the call site and converts that one `TypeError` into
`NoCredentials`. A run without credentials now produces a fully ranked queue and
skips only the letters.

---

## Things worth revisiting

- **Feed `why_match` back into ranking.** The model already judges fit for the
  top 25 and its judgment caught bug #9 before the rules did. Demoting roles it
  flags as a stretch would be cheap.
- **Workday autofill.** Roughly 30% of large-employer postings; account-gated and
  multi-step. A real project.
- **Reply tracking.** `outreach.status` has a `replied` state that nothing sets.
  Would need Gmail read scope — a deliberate escalation, currently declined.
- **Score calibration.** The weights are reasoned, not fitted. After a few
  hundred applications, outcomes could tune them.
