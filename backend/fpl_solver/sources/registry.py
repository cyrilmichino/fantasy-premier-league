"""Looks up a `--source` id and fetches its predictions.

Onside Arena was dropped from v1: its `robots.txt` blocks scraping. FPL
Copilot only covers ~25 players and so is never offered on its own - it's
folded into `consensus` as one more input, alongside the FPL official
`ep_next` figure.
"""

from __future__ import annotations

import sys

import httpx

from fpl_solver.domain import Prediction
from fpl_solver.fpl_api import FplClient, next_gameweek, parse_gameweeks, parse_players
from fpl_solver.sources.base import SourceError
from fpl_solver.sources.consensus import consensus
from fpl_solver.sources.fpl_copilot import FplCopilot
from fpl_solver.sources.fpl_official import FplOfficial
from fpl_solver.sources.matching import team_aliases

SOURCE_IDS = ("consensus", "fpl_official")


def fetch_predictions(
    source_id: str, gameweeks: range, *, client: FplClient, http: httpx.Client
) -> list[Prediction]:
    bootstrap = client.bootstrap()
    next_gw = next_gameweek(parse_gameweeks(bootstrap)).id

    if source_id == "fpl_official":
        return FplOfficial(bootstrap, next_gw).fetch(gameweeks)

    if source_id == "consensus":
        players = parse_players(bootstrap)
        sources = (
            FplOfficial(bootstrap, next_gw),
            FplCopilot(http, players, team_aliases(bootstrap)),
        )
        by_source: dict[str, list[Prediction]] = {}
        for source in sources:
            try:
                by_source[source.id] = source.fetch(gameweeks)
            except SourceError as exc:
                print(f"warning: {source.name} unavailable: {exc}", file=sys.stderr)
        if not by_source:
            raise SourceError("no prediction sources available")
        return consensus(by_source)

    raise SourceError(f"unknown source: {source_id}")
