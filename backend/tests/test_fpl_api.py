import httpx
import pytest

from fpl_solver.fpl_api import (
    FplClient,
    FplUnavailable,
    TeamNotFound,
    next_gameweek,
    parse_gameweeks,
    parse_players,
    team_fixture_counts,
)
from tests.factories import make_bootstrap, make_pool

BASE_URL = "https://example.com/api/"


def _client(handler) -> FplClient:
    return FplClient(http=httpx.Client(transport=httpx.MockTransport(handler)), base_url=BASE_URL)


# --- parse_players -----------------------------------------------------


def test_parse_players_maps_position_price_and_chance():
    boot = make_bootstrap(make_pool())
    boot["elements"][0].update(chance_of_playing_next_round=50, status="d")
    players = parse_players(boot)
    p = players[boot["elements"][0]["id"]]
    assert p.position == "GK" and p.price == 50 and p.chance_next == 0.5


def test_unavailable_without_news_has_zero_chance():
    boot = make_bootstrap(make_pool())
    boot["elements"][0].update(chance_of_playing_next_round=None, status="u")
    players = parse_players(boot)
    p = players[boot["elements"][0]["id"]]
    assert p.chance_next == 0.0


def test_available_without_news_has_full_chance():
    boot = make_bootstrap(make_pool())
    boot["elements"][0].update(chance_of_playing_next_round=None, status="a")
    players = parse_players(boot)
    p = players[boot["elements"][0]["id"]]
    assert p.chance_next == 1.0


def test_parse_players_maps_full_name_and_team_short():
    boot = make_bootstrap(make_pool())
    el = boot["elements"][0]
    el.update(first_name="Erling", second_name="Haaland")
    team_short = next(t["short_name"] for t in boot["teams"] if t["id"] == el["team"])
    players = parse_players(boot)
    p = players[el["id"]]
    assert p.full_name == "Erling Haaland"
    assert p.team_short == team_short
    assert p.team_id == el["team"]


def test_parse_players_skips_unknown_element_type():
    boot = make_bootstrap(make_pool())
    boot["elements"][0]["element_type"] = 5  # managers, not a real position
    players = parse_players(boot)
    assert boot["elements"][0]["id"] not in players


# --- parse_gameweeks / next_gameweek ------------------------------------


def test_parse_gameweeks_maps_fields():
    boot = make_bootstrap(make_pool(), gw_next=10)
    gameweeks = parse_gameweeks(boot)
    assert len(gameweeks) == 38
    gw10 = next(gw for gw in gameweeks if gw.id == 10)
    assert gw10.is_next is True
    assert gw10.finished is False
    gw9 = next(gw for gw in gameweeks if gw.id == 9)
    assert gw9.is_current is True
    assert gw9.finished is True


def test_next_gameweek_picks_is_next():
    boot = make_bootstrap(make_pool(), gw_next=10)
    gameweeks = parse_gameweeks(boot)
    gw = next_gameweek(gameweeks)
    assert gw.id == 10


def test_next_gameweek_raises_when_season_finished():
    boot = make_bootstrap(make_pool(), gw_next=10)
    gameweeks = [gw for gw in parse_gameweeks(boot) if not gw.is_next]
    with pytest.raises(ValueError, match="season finished"):
        next_gameweek(gameweeks)


# --- FplClient errors ----------------------------------------------------


def test_entry_404_raises_team_not_found():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/entry/123/"
        return httpx.Response(404)

    client = _client(handler)
    with pytest.raises(TeamNotFound):
        client.entry(123)


def test_server_error_raises_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    client = _client(handler)
    with pytest.raises(FplUnavailable):
        client.bootstrap()


def test_timeout_raises_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timed out", request=request)

    client = _client(handler)
    with pytest.raises(FplUnavailable):
        client.bootstrap()


def test_transport_error_raises_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = _client(handler)
    with pytest.raises(FplUnavailable):
        client.bootstrap()


def test_rate_limit_raises_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    client = _client(handler)
    with pytest.raises(FplUnavailable):
        client.bootstrap()


def test_other_4xx_propagates_as_http_status_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    client = _client(handler)
    with pytest.raises(httpx.HTTPStatusError):
        client.element_summary(456)


# --- FplClient paths and caching ------------------------------------------


def test_bootstrap_cached():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=make_bootstrap(make_pool()))

    client = _client(handler)
    client.bootstrap()
    client.bootstrap()
    assert len(calls) == 1


def test_client_methods_hit_expected_paths():
    requested_paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        if request.url.path.endswith("transfers/"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("fixtures/"):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={})

    client = _client(handler)
    client.entry(123)
    client.entry_history(123)
    client.entry_transfers(123)
    client.entry_picks(123, 10)
    client.element_summary(456)
    client.event_live(16)
    client.fixtures()

    assert requested_paths == [
        "/api/entry/123/",
        "/api/entry/123/history/",
        "/api/entry/123/transfers/",
        "/api/entry/123/event/10/picks/",
        "/api/element-summary/456/",
        "/api/event/16/live/",
        "/api/fixtures/",
    ]


def test_default_client_sets_timeout_and_user_agent():
    client = FplClient()
    assert client._http.timeout == httpx.Timeout(10.0)
    assert client._http.headers["user-agent"] == "fpl-solver/0.1"


# --- FplClient close / context manager ------------------------------------


def test_context_manager_closes_default_client():
    client = FplClient()
    with client:
        pass
    assert client._http.is_closed


def test_context_manager_leaves_injected_client_open():
    injected = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    with FplClient(http=injected) as client:
        assert client is not None
    assert not injected.is_closed


# --- team_fixture_counts -----------------------------------------------


def test_team_fixture_counts_double_and_blank():
    fx = [
        {"event": 20, "team_h": 1, "team_a": 2},
        {"event": 20, "team_h": 1, "team_a": 3},
        {"event": None, "team_h": 4, "team_a": 5},
    ]
    counts = team_fixture_counts(fx)
    assert counts[(1, 20)] == 2 and counts[(2, 20)] == 1 and (4, 20) not in counts
