"""Shared contract for expected-points prediction sources.

A `PredictionSource` is anything that can produce `Prediction`s for a range
of gameweeks: the FPL official `ep_next` figure, a third-party model, etc.
Sources are kept interchangeable so the engine can combine them (see
`consensus.py`) without caring where a given prediction came from.
"""

from typing import Protocol

import httpx

from fpl_solver.domain import Prediction


class PredictionSource(Protocol):
    id: str
    name: str
    url: str
    full: bool  # covers every player, vs. a partial source like FPL Copilot's top-25

    def fetch(self, gameweeks: range) -> list[Prediction]: ...


class SourceError(Exception):
    """Raised when a source fails to produce predictions."""


def coverage(preds: list[Prediction]) -> set[int]:
    return {p.gameweek for p in preds}


def fetch_text(http: httpx.Client, url: str) -> str:
    """GET `url` and return its body text, mapping every way a scraped
    third-party source's request can fail onto `SourceError`.

    `httpx.RequestError` covers timeouts, connection failures, decoding
    errors and too-many-redirects alike - anything short of getting a
    response back at all. A non-2xx response (including a 3xx a scraper
    shouldn't be following) is treated the same way, since there's no
    recovering a page to parse from it either."""
    try:
        response = http.get(url)
    except httpx.RequestError as exc:
        raise SourceError(f"request failed fetching {url}") from exc

    if not (200 <= response.status_code < 300):
        raise SourceError(f"{response.status_code} fetching {url}")

    return response.text
