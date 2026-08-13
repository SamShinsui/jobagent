"""Shared text normalization for job descriptions.

Boards vary in how they encode the body: Greenhouse returns HTML that is itself
HTML-escaped (so `<p>` arrives as `&lt;p&gt;`), Lever returns real HTML, Ashby
returns either depending on the field. Unescaping has to happen *before* tag
stripping or escaped markup survives into the prompt as literal `<p>` text.
"""
from __future__ import annotations

import html
import re

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")
_NL = re.compile(r"\n{3,}")


def strip_html(raw: str | None, *, passes: int = 2) -> str:
    """Return readable plain text from a possibly double-escaped HTML blob."""
    if not raw:
        return ""
    text = raw
    # Two passes: one to decode &lt;p&gt; into <p>, one to decode any entities
    # (&amp;, &nbsp;) that were nested inside it.
    for _ in range(passes):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    text = _TAG.sub(" ", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ")
    text = _WS.sub(" ", text)
    text = _NL.sub("\n\n", text)
    return text.strip()
