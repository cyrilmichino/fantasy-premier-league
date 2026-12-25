"""Test factories for domain objects.

Keep these cheap and deterministic: every player gets a unique web_name/
full_name, a default status of "a" (available) and chance_next of 1.0, so
tests only need to override what they actually care about.
"""

import re
from datetime import UTC, datetime, timedelta

import httpx

from fpl_solver import rules
from fpl_solver.domain import OwnedPlayer, Player, Prediction, SquadState

_POSITIONS = ("GK", "DEF", "MID", "FWD")
_POSITION_CODES = {"GK": 1, "DEF": 2, "MID": 3, "FWD": 4}
_SEASON_START = datetime(2024, 8, 16, 18, 30, tzinfo=UTC)


def make_player(id: int, position: str, team_id: int, price: int = 50, **kw) -> Player:
    fields = {
        "id": id,
        "web_name": f"P{id}",
        "full_name": f"Player {id}",
        "team_id": team_id,
        "team_short": f"T{team_id:02d}",
        "position": position,
        "price": price,
        "status": "a",
        "chance_next": 1.0,
    }
    fields.update(kw)
    return Player(**fields)


def make_pool(
    per_team: tuple[int, int, int, int] = (2, 5, 5, 3),
    teams: int = 20,
    price: int = 50,
) -> dict[int, Player]:
    pool: dict[int, Player] = {}
    next_id = 1
    for team_id in range(1, teams + 1):
        for position, count in zip(_POSITIONS, per_team):
            for _ in range(count):
                pool[next_id] = make_player(next_id, position, team_id, price=price)
                next_id += 1
    return pool


def make_squad(
    players: dict[int, Player],
    ids,
    bank: int = 0,
    free_transfers: int = 1,
    next_gw: int = 10,
    chips=rules.CHIPS,
) -> SquadState:
    owned = tuple(
        OwnedPlayer(
            player_id=player_id,
            purchase_price=players[player_id].price,
            selling_price=players[player_id].price,
        )
        for player_id in ids
    )
    return SquadState(
        team_id=1,
        next_gw=next_gw,
        players=owned,
        bank=bank,
        free_transfers=free_transfers,
        chips_available=frozenset(chips),
    )


def flat_predictions(
    players,
    gws,
    xp: float = 2.0,
    overrides: dict[tuple[int, int], float] = {},  # noqa: B006 - read-only, never mutated
) -> list[Prediction]:
    if hasattr(players, "values"):
        player_ids = list(players.keys())
    else:
        player_ids = [p.id if isinstance(p, Player) else p for p in players]

    return [
        Prediction(
            player_id=player_id,
            gameweek=gw,
            xp=overrides.get((player_id, gw), xp),
            play_prob=None,
        )
        for player_id in player_ids
        for gw in gws
    ]


def make_bootstrap(
    players: dict[int, Player], gw_next: int = 10, not_data_checked: frozenset[int] = frozenset()
) -> dict:
    player_list = list(players.values()) if hasattr(players, "values") else list(players)

    elements = []
    team_short_names: dict[int, str] = {}
    for p in player_list:
        first_name, _, second_name = p.full_name.partition(" ")
        elements.append(
            {
                "id": p.id,
                "web_name": p.web_name,
                "first_name": first_name,
                "second_name": second_name,
                "team": p.team_id,
                "element_type": _POSITION_CODES[p.position],
                "now_cost": p.price,
                "status": p.status,
                "chance_of_playing_next_round": None,
                "ep_next": "2.0",
            }
        )
        team_short_names.setdefault(p.team_id, p.team_short)

    teams = [
        {"id": team_id, "name": f"Team {team_id}", "short_name": short_name}
        for team_id, short_name in sorted(team_short_names.items())
    ]

    events = []
    for gw in range(1, rules.LAST_GAMEWEEK + 1):
        deadline = _SEASON_START + timedelta(weeks=gw - 1)
        events.append(
            {
                "id": gw,
                "deadline_time": deadline.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "finished": gw < gw_next,
                "is_current": gw == gw_next - 1,
                "is_next": gw == gw_next,
                "data_checked": gw < gw_next and gw not in not_data_checked,
            }
        )

    return {"elements": elements, "teams": teams, "events": events}


def make_entry_responses(
    team_id: int,
    *,
    picks: dict[int, list[int]],
    bank: dict[int, int],
    started_event: int = 1,
    transfers: list[dict] | None = None,
    chips: list[dict] | None = None,
    element_summaries: dict[int, list[dict]] | None = None,
    element_summary_errors: dict[int, int] | None = None,
):
    """Build a `httpx.MockTransport` handler serving one manager's entry/,
    history/, transfers/, picks/ and element-summary/ JSON.

    `picks` and `bank` are keyed by gameweek (only the gameweeks a test
    actually expects to be queried need an entry). `element_summaries` is
    keyed by player id; a player with no entry 404s, same as the real API
    for an unknown id. `element_summary_errors` maps a player id to an HTTP
    status code to return instead (e.g. 429, 403), for testing error
    handling other than the plain "no history" 404 case.
    """
    transfers = transfers if transfers is not None else []
    chips = chips if chips is not None else []
    element_summaries = element_summaries if element_summaries is not None else {}
    element_summary_errors = element_summary_errors if element_summary_errors is not None else {}

    picks_re = re.compile(rf"/api/entry/{team_id}/event/(\d+)/picks/")
    summary_re = re.compile(r"/api/element-summary/(\d+)/")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path

        if match := picks_re.fullmatch(path):
            gw = int(match.group(1))
            return httpx.Response(
                200,
                json={"picks": [{"element": pid} for pid in picks[gw]], "entry_history": {}},
            )

        if match := summary_re.fullmatch(path):
            pid = int(match.group(1))
            if pid in element_summary_errors:
                return httpx.Response(element_summary_errors[pid])
            if pid not in element_summaries:
                return httpx.Response(404)
            return httpx.Response(200, json={"history": element_summaries[pid]})

        if path == f"/api/entry/{team_id}/":
            return httpx.Response(200, json={"id": team_id, "started_event": started_event})

        if path == f"/api/entry/{team_id}/history/":
            current = [{"event": gw, "bank": b} for gw, b in bank.items()]
            return httpx.Response(200, json={"current": current, "chips": chips})

        if path == f"/api/entry/{team_id}/transfers/":
            return httpx.Response(200, json=transfers)

        raise AssertionError(f"unexpected path requested: {path}")

    return handler
