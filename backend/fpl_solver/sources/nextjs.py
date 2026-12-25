"""Shared helpers for scraping data out of a Next.js server-rendered page's
RSC "flight" payload (`self.__next_f.push([1, "..."])`), common to any source
whose site ships its table data this way rather than via a separate JSON/CSV
endpoint."""

from __future__ import annotations

import json
import re

_FLIGHT_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', re.DOTALL)


def flight_text(html: str) -> str:
    """Decode every `self.__next_f.push([1, "..."])` chunk in `html` and join
    them in order.

    Next.js can split a single flight payload across several `push` calls, so
    every chunk must be decoded and joined back in order before any searching
    happens - otherwise data that straddles two chunks would never be found
    whole in either one. A chunk that fails to decode (e.g. truncated/invalid
    escape sequences) is skipped rather than failing the whole page."""
    chunks = []
    for match in _FLIGHT_PUSH_RE.finditer(html):
        try:
            chunks.append(json.loads('"' + match.group(1) + '"'))
        except json.JSONDecodeError:
            continue

    return "".join(chunks)


def json_container_end(text: str, start: int) -> int:
    """Return the index just past the `[`/`{` opened at `start`, respecting
    quoted strings (so brackets/braces inside string values don't confuse the
    depth count)."""
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
            if depth == 0:
                return i + 1
    raise ValueError("unterminated JSON container in flight payload")
