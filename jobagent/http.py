"""Thin HTTP helper. Stdlib only so the sources have no hard dependency."""
from __future__ import annotations

import gzip
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import SETTINGS


class FetchError(Exception):
    """Transport or protocol failure. Retryable unless it's a DeadEndpoint."""


class DeadEndpoint(FetchError):
    """The endpoint answered and said this board does not exist (404/401/403).

    Distinct from FetchError so `verify --prune` only removes tokens the server
    actually rejected, never ones that failed on a local network or TLS problem.
    """


def _ssl_context() -> ssl.SSLContext:
    """python.org builds on macOS ship without a populated system trust store,
    so fall back to certifi's bundle rather than failing every request.
    """
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


_CTX = _ssl_context()


def get_json(url: str, *, headers: dict | None = None, params: dict | None = None,
             retries: int = 2) -> dict | list:
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    hdrs = {
        "User-Agent": SETTINGS.user_agent,
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
    }
    if headers:
        hdrs.update(headers)

    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=SETTINGS.http_timeout,
                                        context=_CTX) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            # The server answered: this board genuinely isn't there.
            if e.code in (404, 401, 403):
                raise DeadEndpoint(f"HTTP {e.code}") from e
            last = e
        except Exception as e:  # timeouts, DNS, malformed JSON
            last = e
        if attempt < retries:
            time.sleep(1.5 * (attempt + 1))
    raise FetchError(f"failed after {retries + 1} tries: {url} ({last})")
