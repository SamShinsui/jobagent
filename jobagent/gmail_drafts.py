"""Create Gmail drafts (never sends).

Scope is gmail.compose — it can create drafts but cannot send mail, cannot read
your inbox, and cannot delete anything. That's the narrowest scope that does the
job, and it means a bug here can't email anyone on your behalf.

Setup:
  1. console.cloud.google.com -> new project -> enable the Gmail API
  2. OAuth consent screen -> External -> add your own address as a test user
  3. Credentials -> OAuth client ID -> Desktop app -> download JSON
  4. Save it as data/gmail_credentials.json
  5. First run opens a browser once; the token is cached in data/gmail_token.json
"""
from __future__ import annotations

import base64
from email.message import EmailMessage
from pathlib import Path

from .config import DATA_DIR, load_profile

SCOPES = ["https://www.googleapis.com/auth/gmail.compose"]
CREDENTIALS = DATA_DIR / "gmail_credentials.json"
TOKEN = DATA_DIR / "gmail_token.json"


class GmailUnavailable(RuntimeError):
    pass


def _service():
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as e:
        raise GmailUnavailable(
            "Gmail deps missing. pip install google-api-python-client "
            "google-auth-oauthlib"
        ) from e

    creds = None
    if TOKEN.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not CREDENTIALS.exists():
                raise GmailUnavailable(
                    f"missing {CREDENTIALS} — see the setup steps in this module's docstring"
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS), SCOPES)
            creds = flow.run_local_server(port=0)
        TOKEN.write_text(creds.to_json(), encoding="utf-8")
        TOKEN.chmod(0o600)
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def signature() -> str:
    p = load_profile()
    parts = [p["name"], f"{p['degree']} '{p['graduation']} · {p['school']}", p["phone"], p["email"]]
    links = [x for x in (p.get("linkedin"), p.get("github")) if x]
    return "\n".join(parts + links)


def create_draft(to: str, subject: str, body: str, *, service=None) -> str:
    """Returns the Gmail draft id. Never sends."""
    service = service or _service()
    profile = load_profile()

    msg = EmailMessage()
    msg["To"] = to
    msg["From"] = profile["email"]
    msg["Subject"] = subject
    msg.set_content(f"{body.strip()}\n\n--\n{signature()}")

    encoded = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    draft = service.users().drafts().create(
        userId="me", body={"message": {"raw": encoded}}
    ).execute()
    return draft["id"]


def open_service():
    """Build once and reuse across a batch of drafts."""
    return _service()
