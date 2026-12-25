import httpx
import pytest

from fpl_solver.domain import Player, Prediction
from fpl_solver.fpl_api import FplClient
from fpl_solver.sources.base import SourceError
from fpl_solver.sources.recent_form import RecentForm
from tests.factories import make_bootstrap, make_player

BASE_URL = "https://example.com/api/"


def _live_payload(points: dict[int, int]) -> dict:
    return {"elements": [{"id": pid, "stats": {"total_points": pts}} for pid, pts in points.items()]}


def _fixture(event: int, team_h: int, team_a: int) -> dict:
    return {"event": event, "team_h": team_h, "team_a": team_a}


def _client(
    *,
    gw_next: int,
    players: dict[int, Player],
    live: dict[int, dict] | None = None,
    fixtures: list[dict] | None = None,
    calls: list[str] | None = None,
) -> FplClient:
    bootstrap = make_bootstrap(players, gw_next=gw_next)
    live = live or {}
    fixtures = fixtures if fixtures is not None else []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if calls is not None:
            calls.append(path)
        if path == "/api/bootstrap-static/":
            return httpx.Response(200, json=bootstrap)
        if path == "/api/fixtures/":
            return httpx.Response(200, json=fixtures)
        if path.startswith("/api/event/") and path.endswith("/live/"):
            gw = int(path.split("/")[3])
            return httpx.Response(200, json=live.get(gw, {"elements": []}))
        raise AssertionError(f"unexpected path requested: {path}")

    return FplClient(http=httpx.Client(transport=httpx.MockTransport(handler)), base_url=BASE_URL)


def test_per_fixture_average_over_window():
    player = make_player(1, "MID", team_id=1)
    players = {1: player}
    live = {gw: _live_payload({1: 2}) for gw in range(5, 10)}  # GW5-9, 2 pts each = 10 total
    fixtures = [_fixture(gw, 1, 99) for gw in range(5, 11)]  # 1 fixture/week, incl. GW10
    client = _client(gw_next=10, players=players, live=live, fixtures=fixtures)

    preds = RecentForm(client, players, next_gw=10).fetch(range(10, 11))

    assert preds == [Prediction(player_id=1, gameweek=10, xp=2.0, play_prob=1.0)]


def test_past_double_gameweek_not_double_counted():
    player = make_player(1, "MID", team_id=1)
    players = {1: player}
    live = {
        5: _live_payload({1: 2}),
        6: _live_payload({1: 2}),
        7: _live_payload({1: 2}),
        8: _live_payload({1: 2}),
        9: _live_payload({1: 4}),  # one combined event_live total for the double GW
    }
    fixtures = (
        [_fixture(gw, 1, 99) for gw in range(5, 9)]
        + [_fixture(9, 1, 99), _fixture(9, 98, 1)]  # GW9 double: two fixtures
        + [_fixture(10, 1, 99)]
    )
    client = _client(gw_next=10, players=players, live=live, fixtures=fixtures)

    preds = RecentForm(client, players, next_gw=10).fetch(range(10, 11))

    # 12 pts over 6 fixtures = 2.0 per fixture, not 12 pts / 5 weeks = 2.4
    assert preds[0].xp == 2.0


def test_blank_and_double_in_horizon():
    player = make_player(1, "MID", team_id=1)
    players = {1: player}
    live = {gw: _live_payload({1: 2}) for gw in range(5, 10)}  # 10 pts / 5 fixtures = 2.0
    fixtures = [_fixture(gw, 1, 99) for gw in range(5, 10)]
    # GW12: no fixture for team 1 (blank). GW13: double.
    fixtures += [_fixture(13, 1, 99), _fixture(13, 98, 1)]
    client = _client(gw_next=10, players=players, live=live, fixtures=fixtures)

    preds = RecentForm(client, players, next_gw=10).fetch(range(12, 14))

    by_gw = {p.gameweek: p.xp for p in preds}
    assert by_gw[12] == 0.0
    assert by_gw[13] == 4.0  # 2 x per_fixture (2.0)


def test_next_gw_scaled_by_chance():
    player = make_player(1, "MID", team_id=1, chance_next=0.5)
    players = {1: player}
    live = {gw: _live_payload({1: 2}) for gw in range(5, 10)}  # per_fixture 2.0
    fixtures = [_fixture(gw, 1, 99) for gw in range(5, 10)]
    fixtures += [_fixture(10, 1, 99), _fixture(11, 1, 99)]
    client = _client(gw_next=10, players=players, live=live, fixtures=fixtures)

    preds = RecentForm(client, players, next_gw=10).fetch(range(10, 12))

    by_gw = {p.gameweek: p for p in preds}
    assert by_gw[10].xp == 1.0  # 2.0 per_fixture x chance_next 0.5
    assert by_gw[10].play_prob == 0.5
    assert by_gw[11].xp == 2.0  # unscaled
    assert by_gw[11].play_prob is None


def test_early_season_uses_available_weeks():
    player = make_player(1, "MID", team_id=1)
    players = {1: player}
    live = {1: _live_payload({1: 3}), 2: _live_payload({1: 3})}
    fixtures = [_fixture(1, 1, 99), _fixture(2, 1, 99), _fixture(3, 1, 99)]
    calls: list[str] = []
    client = _client(gw_next=3, players=players, live=live, fixtures=fixtures, calls=calls)

    preds = RecentForm(client, players, next_gw=3).fetch(range(3, 4))

    assert preds[0].xp == 3.0  # (3 + 3) pts / 2 fixtures (GW1-2 only)
    live_calls = sorted(c for c in calls if c.startswith("/api/event/"))
    assert live_calls == ["/api/event/1/live/", "/api/event/2/live/"]


def test_no_finished_weeks_raises():
    player = make_player(1, "MID", team_id=1)
    players = {1: player}
    client = _client(gw_next=1, players=players)

    with pytest.raises(SourceError, match="no finished gameweeks yet"):
        RecentForm(client, players, next_gw=1).fetch(range(1, 2))


def test_one_request_per_past_week_plus_fixtures():
    player = make_player(1, "MID", team_id=1)
    players = {1: player}
    live = {gw: _live_payload({1: 2}) for gw in range(5, 10)}
    fixtures = [_fixture(gw, 1, 99) for gw in range(5, 11)]
    calls: list[str] = []
    client = _client(gw_next=10, players=players, live=live, fixtures=fixtures, calls=calls)

    client.bootstrap()  # pre-warm, to prove RecentForm relies on the client's cache
    RecentForm(client, players, next_gw=10).fetch(range(10, 11))

    assert calls.count("/api/bootstrap-static/") == 1
    assert calls.count("/api/fixtures/") == 1
    assert len([c for c in calls if c.startswith("/api/event/") and c.endswith("/live/")]) == 5
