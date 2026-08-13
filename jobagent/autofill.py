"""Playwright autofill for ATS application forms. Stops before submit.

Approach: rather than hardcode selectors per ATS (which break constantly), this
enumerates every visible form control, builds a text "signature" for each from
its label, name, id, placeholder, and aria-label, and matches that signature
against ordered rules. A field only gets filled when a rule matches — anything
unrecognized is left alone and reported, so you always know what to check.

It never clicks submit. The browser stays open with the form filled for review.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache

from .config import PROFILE_DIR, SETTINGS

# Ordered: FIRST MATCH WINS. Question-shaped fields must come before the plain
# identity/location/education fields, because a question's own text contains
# those words — "are you authorized to work in the country in which..." matched
# the `country` rule and got filled with "United States" until this was ordered
# screening-first. Needles are matched on word boundaries (see _match), so
# "city" no longer matches inside "ethnicity".
RULES: list[tuple[tuple[str, ...], str]] = [
    # --- screening questions (must precede location/education) ---------------
    (("legally authorized", "authorized to work", "work authorization",
      "eligible to work", "right to work", "authorization to work"), "work_authorization"),
    (("sponsorship", "sponsor", "visa status", "h-1b", "h1b", "opt", "cpt"),
     "requires_sponsorship"),
    (("18 years", "at least 18", "over 18"), "over_18"),
    (("relocate", "relocation"), "can_relocate"),
    (("start date", "available to start", "earliest start", "when can you start"),
     "start_date"),
    (("notice period",), "notice_period"),
    (("salary", "compensation expectation", "desired pay", "expected pay",
      "pay expectation"), "salary_expectation"),
    (("how did you hear", "how you heard", "referral source"), "how_did_you_hear"),
    (("previously worked", "previously employed", "former employee",
      "currently or have you previously"), "previously_employed"),
    (("non-compete", "noncompete"), "non_compete"),

    # --- EEO (voluntary; declining is a complete answer) ----------------------
    (("hispanic", "latino", "latinx"), "hispanic_latino"),
    (("veteran", "military", "protected veteran"), "veteran_status"),
    (("disability", "disabled"), "disability_status"),
    (("gender", "sex"), "gender"),
    (("race", "ethnicity", "racial"), "race"),

    # --- links (before generic 'website') ------------------------------------
    (("linkedin",), "linkedin"),
    (("github", "gitlab"), "github"),
    (("portfolio",), "portfolio"),
    (("website", "personal site", "blog", "other url"), "website"),

    # --- identity -------------------------------------------------------------
    (("first name", "firstname", "given name", "legal first", "preferred first"),
     "first_name"),
    (("last name", "lastname", "family name", "surname", "legal last"), "last_name"),
    (("full name", "your name", "candidate name", "systemfield_name"), "full_name"),
    (("preferred name", "nickname"), "first_name"),
    (("email", "e-mail"), "email"),
    (("phone", "mobile", "telephone", "cell"), "phone"),

    # --- education ------------------------------------------------------------
    (("school", "university", "college", "institution"), "school"),
    (("degree",), "degree"),
    (("discipline", "field of study", "major", "concentration"), "discipline"),
    (("gpa", "grade point"), "gpa"),
    (("graduation year", "grad year", "year of graduation"), "graduation_year"),
    (("graduation", "expected completion", "end date"), "end_date"),

    # --- location (most generic; last on purpose) -----------------------------
    (("street", "address line", "address 1"), "address"),
    (("city", "town"), "city"),
    (("state", "province", "region"), "state"),
    (("zip", "postal", "postcode"), "zip"),
    (("country",), "country"),
    (("current location", "where are you located", "location"), "location"),
]

# Checkboxes are the one control where a wrong guess can agree to something on
# your behalf — marketing consent, a legal attestation, an arbitration clause.
# Only these keys may ever tick a box; everything else is reported for you.
CHECKBOX_SAFE = frozenset()

# Signatures that must never be auto-filled.
SKIP = ("password", "search", "captcha", "cover letter", "why do you want",
        "tell us about", "additional information", "anything else")

APPLY_BUTTON = re.compile(
    r"^\s*(apply( now| for this job| to this job)?|submit an application)\s*$", re.I)
SUBMIT_WORDS = re.compile(r"submit|send application", re.I)


@dataclass
class Result:
    filled: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    resume_uploaded: bool = False
    error: str | None = None


class PlaywrightMissing(RuntimeError):
    pass


def load_answers() -> dict:
    with open(PROFILE_DIR / "answers.json", encoding="utf-8") as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("_")}


def _norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def _signature(handle) -> str:
    """Everything we can learn about what a control is asking for."""
    parts = []
    for attr in ("name", "id", "placeholder", "aria-label", "data-qa"):
        try:
            parts.append(handle.get_attribute(attr) or "")
        except Exception:  # noqa: BLE001 - detached node
            pass
    # The visible label. Ashby names its custom questions with bare UUIDs, so
    # attributes tell us nothing and the on-screen text is the only signal.
    # Climb ancestors until one carries a modest amount of text — small enough
    # to still be this field's label rather than the whole form.
    try:
        parts.append(handle.evaluate(
            """el => {
                if (el.labels && el.labels.length && el.labels[0].innerText.trim())
                    return el.labels[0].innerText;
                if (el.id) {
                    const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                    if (l && l.innerText.trim()) return l.innerText;
                }
                let node = el, out = '';
                for (let i = 0; i < 4 && node; i++) {
                    node = node.parentElement;
                    if (!node) break;
                    const t = (node.innerText || '').trim();
                    if (t && t.length < 300) { out = t; break; }
                }
                if (out) return out;
                // Last resort: nearest preceding text node/element.
                let prev = el.previousElementSibling;
                while (prev) {
                    const t = (prev.innerText || '').trim();
                    if (t && t.length < 200) return t;
                    prev = prev.previousElementSibling;
                }
                return '';
            }"""))
    except Exception:  # noqa: BLE001
        pass
    return _norm(" ".join(p for p in parts if p))


@lru_cache(maxsize=2048)
def _needle(n: str) -> re.Pattern:
    """Word-boundary match. Without this, 'city' matches inside 'ethnicity'
    and 'sex' inside 'sexual', which silently fills the wrong answer.
    """
    return re.compile(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])", re.I)


def _match(signature: str) -> str | None:
    if any(_needle(s).search(signature) for s in SKIP):
        return None
    for needles, key in RULES:
        if any(_needle(n).search(signature) for n in needles):
            return key
    return None


def _pick_option(options: list[str], want: str) -> str | None:
    """Choose the dropdown option closest to the answer we want."""
    want_n = _norm(want)
    if not want_n:
        return None
    opts = [(o, _norm(o)) for o in options if _norm(o)]
    for original, norm in opts:  # exact
        if norm == want_n:
            return original
    for original, norm in opts:  # containment either way
        if want_n in norm or norm in want_n:
            return original
    # "Decline to self-identify" has many phrasings across vendors.
    if "decline" in want_n or "wish to answer" in want_n or "do not want" in want_n:
        for original, norm in opts:
            if any(t in norm for t in ("decline", "not wish", "do not want",
                                       "prefer not", "choose not")):
                return original
    if want_n in ("yes", "no"):
        for original, norm in opts:
            if norm.startswith(want_n):
                return original
    return None


IGNORED_FRAMES = re.compile(r"recaptcha|googletagmanager|doubleclick|hcaptcha", re.I)


def apply_urls(url: str) -> list[str]:
    """Conventional apply-form URLs for a listing page, best guess first."""
    base = url.split("?")[0].rstrip("/")
    out = []
    if "lever.co" in base and not base.endswith("/apply"):
        out.append(base + "/apply")
    if "ashbyhq.com" in base and not base.endswith("/application"):
        out.append(base + "/application")
    if "greenhouse.io" in base and not base.endswith("/apply"):
        out.append(base + "/apply")
    return out


def form_frames(page) -> list:
    """Frames that actually contain the application form.

    Company career pages routinely embed the ATS form in an iframe (Databricks
    serves a greenhouse.io/embed/job_app frame with 41 controls while the host
    page has none), so filling only the main frame silently does nothing.
    """
    candidates = []
    for f in page.frames:
        if IGNORED_FRAMES.search(f.url or ""):
            continue
        try:
            n = len(f.query_selector_all("input:not([type=hidden]), textarea, select"))
        except Exception:  # noqa: BLE001 - frame detached mid-scan
            continue
        if n:
            candidates.append((n, f))
    # Richest frame first, so the real form is handled before any newsletter box.
    return [f for _, f in sorted(candidates, key=lambda t: -t[0])]


def fill(page, answers: dict, resume_pdf, result: Result) -> None:
    # Some boards hide the form behind an Apply button.
    for frame in [page, *page.frames]:
        try:
            for btn in frame.query_selector_all("button, a[role=button], a.btn"):
                if btn.is_visible() and APPLY_BUTTON.match(btn.inner_text() or ""):
                    btn.click()
                    page.wait_for_timeout(1500)
                    raise StopIteration
        except StopIteration:
            break
        except Exception:  # noqa: BLE001
            continue

    frames = form_frames(page)
    if not frames:
        result.error = "no form fields found on the page"
        return

    # Resume upload first — many forms parse it and prefill other fields.
    if resume_pdf and resume_pdf.exists():
        for frame in frames:
            for inp in frame.query_selector_all("input[type=file]"):
                try:
                    inp.set_input_files(str(resume_pdf))
                    result.resume_uploaded = True
                    page.wait_for_timeout(2500)  # let the parser populate fields
                    break
                except Exception:  # noqa: BLE001
                    continue
            if result.resume_uploaded:
                break

    for frame in frames:
        _fill_frame(frame, answers, result)


def _fill_frame(frame, answers: dict, result: Result) -> None:
    for el in frame.query_selector_all("input, textarea, select"):
        try:
            if not el.is_visible() or not el.is_enabled():
                continue
            tag = el.evaluate("e => e.tagName.toLowerCase()")
            itype = (el.get_attribute("type") or "text").lower()
            if itype in ("hidden", "file", "submit", "button", "password"):
                continue

            sig = _signature(el)
            key = _match(sig)
            label = (sig[:58] or f"<{tag}>").strip()

            if not key:
                if itype not in ("checkbox", "radio"):
                    result.skipped.append(label)
                continue

            value = str(answers.get(key, "") or "")
            if not value:
                result.skipped.append(f"{label}  (no answer configured)")
                continue

            if tag == "select":
                opts = el.evaluate("e => Array.from(e.options).map(o => o.text)")
                choice = _pick_option(opts, value)
                if choice is None:
                    result.skipped.append(f"{label}  (no option matched '{value}')")
                    continue
                el.select_option(label=choice)
                result.filled.append(f"{label} = {choice}")

            elif itype == "checkbox":
                # Never tick a box on a guess — see CHECKBOX_SAFE.
                if key in CHECKBOX_SAFE and value.lower() in ("yes", "true"):
                    el.check()
                    result.filled.append(f"{label} = checked")
                else:
                    result.skipped.append(f"{label}  (checkbox — left for you)")

            elif itype == "radio":
                # Only click a radio whose own text matches the intended answer,
                # so "Yes"/"No" pairs can't be answered backwards.
                own = _norm(el.evaluate(
                    "e => (e.labels && e.labels[0] ? e.labels[0].innerText : '')"
                    " || e.value || ''"))
                if own and _pick_option([own], value) and not el.is_checked():
                    el.check()
                    result.filled.append(f"{label} = {own}")

            else:
                if el.input_value():
                    continue  # already populated (often by the resume parser)
                el.fill(value)
                # Bare digits get rejected by some phone widgets.
                if key == "phone" and not el.input_value():
                    el.fill(answers.get("phone_formatted", value))
                result.filled.append(f"{label} = {value}")

        except Exception:  # noqa: BLE001 - never let one field abort the pass
            continue


def apply_to(url: str, *, headed: bool = True, keep_open: bool = True) -> Result:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise PlaywrightMissing(
            "Playwright not installed. Run:\n"
            "  python3 -m pip install playwright\n"
            "  python3 -m playwright install chromium"
        ) from e

    answers = load_answers()
    resume_pdf = SETTINGS.resume_pdf
    result = Result()

    with sync_playwright() as pw:
        # Persistent profile so any ATS logins and cookie banners you dismiss
        # carry over between applications.
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(SETTINGS.browser_profile),
            headless=not headed,
            viewport={"width": 1280, "height": 1000},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1500)
            fill(page, answers, resume_pdf, result)

            # Lever (and some others) keep the form on a separate URL that the
            # listing page only links to. If the listing had no fields, follow
            # the conventional apply path and try once more.
            if result.error == "no form fields found on the page":
                for candidate in apply_urls(page.url):
                    try:
                        page.goto(candidate, wait_until="domcontentloaded", timeout=30000)
                        page.wait_for_timeout(1500)
                    except Exception:  # noqa: BLE001
                        continue
                    if form_frames(page):
                        result = Result()
                        fill(page, answers, resume_pdf, result)
                        break
        except Exception as e:  # noqa: BLE001
            result.error = f"{type(e).__name__}: {e}"

        if keep_open:
            print("\n  Browser is open with the form filled. Review it, fix anything")
            print("  marked below, and press submit yourself.")
            try:
                input("  Press Enter here when you're done to close the browser… ")
            except EOFError:
                pass
        ctx.close()

    return result
