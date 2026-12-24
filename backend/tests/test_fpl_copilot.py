import csv
import json
from pathlib import Path

import httpx
import pytest

from fpl_solver.sources.base import SourceError
from fpl_solver.sources.fpl_copilot import FplCopilot, parse_copilot_csv
from fpl_solver.sources.matching import team_aliases
from tests.factories import make_player

_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "fpl_copilot_sample.csv"


def _fixture_text() -> str:
    return _FIXTURE_PATH.read_text()


def _fixture_rows() -> list[dict]:
    with _FIXTURE_PATH.open() as f:
        return list(csv.DictReader(f))


def _player_pool_from_fixture() -> tuple[dict, dict, dict]:
    """Build a player pool + team aliases from the fixture's own rows, per
    the task's "no unmatched" requirement: every player's web_name/team come
    straight from a captured row, so every row is guaranteed matchable."""
    rows = _fixture_rows()

    team_codes = list(dict.fromkeys(row["team"] for row in rows))
    team_ids = {code: index for index, code in enumerate(team_codes, start=1)}
    bootstrap = {
        "teams": [
            {"id": team_id, "name": f"Team {team_id}", "short_name": code}
            for code, team_id in team_ids.items()
        ]
    }
    aliases = team_aliases(bootstrap)

    players = {}
    for index, row in enumerate(rows, start=1):
        players[index] = make_player(
            index,
            row["position"],
            team_id=team_ids[row["team"]],
            web_name=row["name"],
            full_name=row["name"],
            team_short=row["team"],
        )

    by_name_team = {
        (row["name"], row["team"]): player for row, player in zip(rows, players.values())
    }
    return players, aliases, by_name_team


def _flight_html(players: list[dict]) -> str:
    """A minimal page embedding a Next.js RSC flight payload shaped like the
    real fplcopilot.com/expected-points response: a `self.__next_f.push([1,
    "..."])` call whose decoded string contains `"seed":{"players":[...]}}`.
    """
    payload = json.dumps({"seed": {"players": players, "meta": {}}})
    escaped = json.dumps(payload)[1:-1]
    return f'<html><body><script>self.__next_f.push([1,"{escaped}"])</script></body></html>'


def test_parses_exact_xp_for_two_gameweeks():
    players, aliases, by_name_team = _player_pool_from_fixture()
    haaland = by_name_team[("Haaland", "MCI")]

    predictions, unmatched = parse_copilot_csv(_fixture_text(), players, aliases)

    by_gw = {p.gameweek: p for p in predictions if p.player_id == haaland.id}
    assert by_gw[17].xp == 6.16
    assert by_gw[18].xp == 6.77
    assert unmatched == []


def test_play_prob_derived_from_minutes():
    players, aliases, by_name_team = _player_pool_from_fixture()
    haaland = by_name_team[("Haaland", "MCI")]

    predictions, _ = parse_copilot_csv(_fixture_text(), players, aliases)

    by_gw = {p.gameweek: p for p in predictions if p.player_id == haaland.id}
    assert by_gw[17].play_prob == pytest.approx(81.0 / 90)
    assert by_gw[18].play_prob == pytest.approx(87.0 / 90)


def test_no_fixture_rows_unmatched():
    players, aliases, _ = _player_pool_from_fixture()

    _, unmatched = parse_copilot_csv(_fixture_text(), players, aliases)

    assert unmatched == []


def test_copilot_attributes():
    source = FplCopilot(
        httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))), {}, {}
    )
    assert source.id == "fpl_copilot"
    assert source.name == "FPL Copilot"
    assert source.url == "https://fplcopilot.com/expected-points"


def _seed_player(
    player_id: int, name: str, team: str, position: str, gameweeks: list[tuple[int, float, float]]
):
    return {
        "id": player_id,
        "name": name,
        "team": team,
        "position": position,
        "price": 5.0,
        "gameweeks": [{"gw": gw, "minutes": mins, "points": pts} for gw, mins, pts in gameweeks],
    }


def _bootstrap_for(team_codes: list[str]) -> dict:
    return {
        "teams": [
            {"id": index, "name": f"Team {index}", "short_name": code}
            for index, code in enumerate(team_codes, start=1)
        ]
    }


def test_fetch_filters_to_requested_gameweeks_and_matches_player():
    seed_players = [
        _seed_player(
            1, "Haaland", "MCI", "FWD", [(17, 81.0, 6.16), (18, 87.0, 6.77), (19, 85.9, 6.73)]
        ),
    ]
    html = _flight_html(seed_players)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    http = httpx.Client(transport=transport)

    players = {
        1: make_player(
            1, "FWD", team_id=1, web_name="Haaland", full_name="Haaland", team_short="MCI"
        )
    }
    aliases = team_aliases(_bootstrap_for(["MCI"]))

    source = FplCopilot(http, players, aliases)
    predictions = source.fetch(range(17, 19))

    assert {p.gameweek for p in predictions} == {17, 18}
    assert all(p.player_id == 1 for p in predictions)


def test_fetch_raises_source_error_on_http_failure():
    transport = httpx.MockTransport(lambda request: httpx.Response(500))
    http = httpx.Client(transport=transport)

    source = FplCopilot(http, {}, {})

    with pytest.raises(SourceError):
        source.fetch(range(17, 20))


def test_fetch_raises_source_error_when_over_5_percent_unmatched():
    seed_players = [
        _seed_player(i, f"Unknown{i}", "MCI", "FWD", [(17, 90.0, 5.0)]) for i in range(1, 21)
    ]
    html = _flight_html(seed_players)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    http = httpx.Client(transport=transport)

    # None of the seeded names are in this pool, so every one of the 20 rows
    # is unmatched - well over the 5% threshold.
    players = {
        1: make_player(
            1, "FWD", team_id=1, web_name="SomeoneElse", full_name="Someone Else", team_short="MCI"
        )
    }
    aliases = team_aliases(_bootstrap_for(["MCI"]))

    source = FplCopilot(http, players, aliases)

    with pytest.raises(SourceError):
        source.fetch(range(17, 20))


def test_fetch_raises_source_error_when_no_players_found():
    html = "<html><body>no data here</body></html>"
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    http = httpx.Client(transport=transport)

    source = FplCopilot(http, {}, {})

    with pytest.raises(SourceError):
        source.fetch(range(17, 20))


def _flight_html_raw(payload: dict) -> str:
    """Like `_flight_html`, but takes the whole decoded payload verbatim
    (not wrapped in {"seed": {...}}), so a test can place a decoy
    `"players":[...]` array wherever it likes relative to the real one."""
    text = json.dumps(payload)
    escaped = json.dumps(text)[1:-1]
    return f'<html><body><script>self.__next_f.push([1,"{escaped}"])</script></body></html>'


def test_fetch_skips_decoy_players_array_and_uses_real_seed():
    decoy = [{"id": 1, "label": "x"}]
    real = [_seed_player(1, "Haaland", "MCI", "FWD", [(17, 81.0, 6.16)])]
    html = _flight_html_raw({"noise": {"players": decoy}, "seed": {"players": real, "meta": {}}})

    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    http = httpx.Client(transport=transport)
    players = {
        1: make_player(
            1, "FWD", team_id=1, web_name="Haaland", full_name="Haaland", team_short="MCI"
        )
    }
    aliases = team_aliases(_bootstrap_for(["MCI"]))

    source = FplCopilot(http, players, aliases)
    predictions = source.fetch(range(17, 18))

    assert len(predictions) == 1
    assert predictions[0].player_id == 1


def test_fetch_raises_when_only_decoy_players_array_present():
    decoy = [{"id": 1, "label": "x"}]
    html = _flight_html_raw({"noise": {"players": decoy}})

    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    http = httpx.Client(transport=transport)

    source = FplCopilot(http, {}, {})

    with pytest.raises(SourceError):
        source.fetch(range(17, 20))


def test_fetch_preserves_full_float_precision():
    seed_players = [_seed_player(1, "Haaland", "MCI", "FWD", [(17, 81.0, 6.165)])]
    html = _flight_html(seed_players)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    http = httpx.Client(transport=transport)

    players = {
        1: make_player(
            1, "FWD", team_id=1, web_name="Haaland", full_name="Haaland", team_short="MCI"
        )
    }
    aliases = team_aliases(_bootstrap_for(["MCI"]))

    source = FplCopilot(http, players, aliases)
    predictions = source.fetch(range(17, 18))

    assert predictions[0].xp == 6.165
