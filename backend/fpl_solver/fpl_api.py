"""FPL public API client and bootstrap-static parsers.

`FplClient` is a thin wrapper over the FPL endpoints we need: it builds URLs,
maps HTTP failure modes onto `TeamNotFound` / `FplUnavailable`, and caches
`bootstrap()` for the client's lifetime since it's fetched often but changes
rarely. The parsers below turn the raw bootstrap JSON into `Player` /
`Gameweek` domain objects.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Self

import httpx

from fpl_solver.domain import Gameweek, Player

BASE_URL = "https://fantasy.premierleague.com/api/"

_TIMEOUT_SECONDS = 10.0
USER_AGENT = "fpl-solver/0.1"

POSITION_NAMES: dict[int, str] = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}


class TeamNotFound(Exception):
    """Raised when an `entry/` path returns HTTP 404."""


class FplUnavailable(Exception):
    """Raised on 5xx responses, timeouts, or connection errors."""


class FplClient:
    def __init__(self, http: httpx.Client | None = None, base_url: str = BASE_URL) -> None:
        self._owns_http = http is None
        self._http = http or httpx.Client(
            timeout=_TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT}
        )
        self._base_url = base_url
        self._bootstrap: dict | None = None

    def close(self) -> None:
        """Closes the underlying `httpx.Client`, but only one this client
        created itself; a client passed in by the caller is theirs to close."""
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _get(self, path: str) -> dict | list:
        url = f"{self._base_url}{path}"
        try:
            response = self._http.get(url)
        except httpx.TimeoutException as exc:
            raise FplUnavailable(f"timed out fetching {path}") from exc
        except httpx.TransportError as exc:
            raise FplUnavailable(f"transport error fetching {path}") from exc

        if response.status_code == 404 and path.startswith("entry/"):
            raise TeamNotFound(path)
        if response.status_code == 429:
            raise FplUnavailable(f"rate limited fetching {path}")
        if response.status_code >= 500:
            raise FplUnavailable(f"{response.status_code} fetching {path}")
        response.raise_for_status()
        return response.json()

    def bootstrap(self) -> dict:
        if self._bootstrap is None:
            self._bootstrap = self._get("bootstrap-static/")
        return self._bootstrap

    def entry(self, team_id: int) -> dict:
        return self._get(f"entry/{team_id}/")

    def entry_history(self, team_id: int) -> dict:
        return self._get(f"entry/{team_id}/history/")

    def entry_transfers(self, team_id: int) -> list[dict]:
        return self._get(f"entry/{team_id}/transfers/")

    def entry_picks(self, team_id: int, gw: int) -> dict:
        return self._get(f"entry/{team_id}/event/{gw}/picks/")

    def element_summary(self, player_id: int) -> dict:
        return self._get(f"element-summary/{player_id}/")

    def event_live(self, gw: int) -> dict:
        return self._get(f"event/{gw}/live/")

    def fixtures(self) -> list[dict]:
        return self._get("fixtures/")


def parse_players(bootstrap: dict) -> dict[int, Player]:
    team_short = {team["id"]: team["short_name"] for team in bootstrap["teams"]}

    players: dict[int, Player] = {}
    for element in bootstrap["elements"]:
        position = POSITION_NAMES.get(element["element_type"])
        if position is None:
            continue

        chance = element["chance_of_playing_next_round"]
        if chance is not None:
            chance_next = chance / 100
        elif element["status"] == "a":
            chance_next = 1.0
        else:
            chance_next = 0.0

        players[element["id"]] = Player(
            id=element["id"],
            web_name=element["web_name"],
            full_name=f"{element['first_name']} {element['second_name']}",
            team_id=element["team"],
            team_short=team_short[element["team"]],
            position=position,
            price=element["now_cost"],
            status=element["status"],
            chance_next=chance_next,
        )
    return players


def parse_gameweeks(bootstrap: dict) -> list[Gameweek]:
    return [
        Gameweek(
            id=event["id"],
            deadline=datetime.fromisoformat(event["deadline_time"]),
            finished=event["finished"],
            is_current=event["is_current"],
            is_next=event["is_next"],
        )
        for event in bootstrap["events"]
    ]


def next_gameweek(gameweeks: list[Gameweek]) -> Gameweek:
    for gameweek in gameweeks:
        if gameweek.is_next:
            return gameweek
    raise ValueError("season finished")


def team_fixture_counts(fixtures: list[dict]) -> dict[tuple[int, int], int]:
    """Count fixtures per (team_id, gameweek), skipping null events."""
    counter: Counter[tuple[int, int]] = Counter()
    for fixture in fixtures:
        event = fixture.get("event")
        if event is None:
            continue
        counter[(fixture["team_h"], event)] += 1
        counter[(fixture["team_a"], event)] += 1
    return dict(counter)
