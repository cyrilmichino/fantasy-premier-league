"""The owner's baseline: each player's recent per-fixture scoring rate,
projected forward.

`per_fixture` is Sigma(total_points) / Sigma(fixtures played) over the last
`window` finished gameweeks, which already evens out double/blank
gameweeks in the past window. Projected forward, it's scaled by the
player's `chance_next` only for the immediate next gameweek, since that's
the only one with a live fitness signal.
"""

from __future__ import annotations

from collections import defaultdict

import httpx

from fpl_solver.domain import Player, Prediction
from fpl_solver.fpl_api import FplClient, FplUnavailable, team_fixture_counts
from fpl_solver.sources.base import SourceError


class RecentForm:
    id = "recent_form"
    name = "Recent form (baseline)"
    url = "https://fantasy.premierleague.com"
    full = True

    def __init__(
        self, client: FplClient, players: dict[int, Player], next_gw: int, window: int = 5
    ) -> None:
        self._client = client
        self._players = players
        self._next_gw = next_gw
        self._window = window

    def fetch(self, gameweeks: range) -> list[Prediction]:
        try:
            return self._fetch(gameweeks)
        except (FplUnavailable, httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise SourceError(f"recent form unavailable: {exc}") from exc

    def _fetch(self, gameweeks: range) -> list[Prediction]:
        past = self._past_gameweeks()
        if not past:
            raise SourceError("no finished gameweeks yet")
        past_set = set(past)

        counts = team_fixture_counts(self._client.fixtures())
        if not any(gw in past_set for _, gw in counts):
            raise SourceError("no fixture data for the recent-form window")
        scheduled_gws = {gw for _, gw in counts}

        points: dict[int, int] = defaultdict(int)
        for gw in past:
            for element in self._client.event_live(gw)["elements"]:
                points[element["id"]] += element["stats"]["total_points"]

        team_fixtures_played: dict[int, int] = {
            team_id: sum(counts.get((team_id, gw), 0) for gw in past)
            for team_id in {p.team_id for p in self._players.values()}
        }

        preds = []
        for player in self._players.values():
            # shortcut: uses the player's current club fixture count for the whole
            # window, so (a) a mid-window transfer mismatches points (earned at
            # his old club) against fixtures (his new club's), and (b) a
            # mid-window league newcomer's points (earned only since joining)
            # are divided by the team's full window fixtures, understating his
            # rate - upgrade to per-week team history if that skews the
            # baseline too much in practice.
            played = team_fixtures_played[player.team_id]
            per_fixture = points[player.id] / played if played else 0.0
            for gw in gameweeks:
                if gw not in scheduled_gws:
                    continue
                xp = per_fixture * counts.get((player.team_id, gw), 0)
                if gw == self._next_gw:
                    xp *= player.chance_next
                    play_prob = player.chance_next
                else:
                    play_prob = None
                if player.status == "u":
                    xp = 0.0
                preds.append(
                    Prediction(player_id=player.id, gameweek=gw, xp=xp, play_prob=play_prob)
                )
        return preds

    def _past_gameweeks(self) -> list[int]:
        """Only confirmed gameweeks: finished and with FPL's post-match data
        checked, so a provisional stats miscount doesn't feed the baseline."""
        events = self._client.bootstrap()["events"]
        finished_before = sorted(
            (
                event["id"]
                for event in events
                if event["finished"]
                and event.get("data_checked", False)
                and event["id"] < self._next_gw
            ),
            reverse=True,
        )
        return finished_before[: self._window]
