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
from fpl_solver.sources.base import SourceError, coverage
from fpl_solver.sources.consensus import consensus
from fpl_solver.sources.fpl_copilot import FplCopilot
from fpl_solver.sources.fpl_form import FplForm
from fpl_solver.sources.fpl_official import FplOfficial
from fpl_solver.sources.matching import team_aliases
from fpl_solver.sources.pundit import Pundit
from fpl_solver.sources.recent_form import RecentForm

SOURCE_IDS = ("consensus", "recent_form", "pundit", "fpl_form", "fpl_official")


def fetch_predictions(
    source_id: str, gameweeks: range, *, client: FplClient, http: httpx.Client
) -> list[Prediction]:
    bootstrap = client.bootstrap()
    next_gw = next_gameweek(parse_gameweeks(bootstrap)).id

    if source_id == "fpl_official":
        return FplOfficial(bootstrap, next_gw).fetch(gameweeks)

    if source_id == "recent_form":
        return RecentForm(client, parse_players(bootstrap), next_gw).fetch(gameweeks)

    if source_id == "pundit":
        return Pundit(http, bootstrap).fetch(gameweeks)

    if source_id == "fpl_form":
        return FplForm(http, bootstrap).fetch(gameweeks)

    if source_id == "consensus":
        players = parse_players(bootstrap)
        sources = (
            FplOfficial(bootstrap, next_gw),
            RecentForm(client, players, next_gw),
            Pundit(http, bootstrap),
            FplForm(http, bootstrap),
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

        full_ids = {source.id for source in sources if source.full}
        succeeded_full_ids = full_ids & by_source.keys()
        if not succeeded_full_ids:
            raise SourceError("no full-coverage prediction source available")

        full_coverage: set[int] = set()
        for sid in succeeded_full_ids:
            full_coverage |= coverage(by_source[sid])

        return [p for p in consensus(by_source) if p.gameweek in full_coverage]

    raise SourceError(f"unknown source: {source_id}")
