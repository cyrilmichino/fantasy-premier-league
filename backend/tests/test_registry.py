import httpx
import pytest

from fpl_solver.domain import Prediction
from fpl_solver.fpl_api import FplClient
from fpl_solver.sources.base import SourceError, coverage
from fpl_solver.sources.fpl_copilot import FplCopilot
from fpl_solver.sources.fpl_official import FplOfficial
from fpl_solver.sources.recent_form import RecentForm
from fpl_solver.sources.registry import fetch_predictions
from tests.factories import make_bootstrap, make_pool

BASE_URL = "https://example.com/api/"


def _client(pool) -> FplClient:
    """An FPL client whose bootstrap/fixtures/live data make `RecentForm`
    succeed with a flat 2.0 xp per player (same as `FplOfficial`'s default
    `ep_next`), so adding it to consensus doesn't change any xp already
    asserted by tests that predate it."""
    bootstrap = make_bootstrap(pool, gw_next=10)
    team_ids = {p.team_id for p in pool.values()}
    fixtures = [
        {"event": gw, "team_h": team_id, "team_a": 99} for team_id in team_ids for gw in range(5, 11)
    ]
    live = {
        gw: {"elements": [{"id": pid, "stats": {"total_points": 2}} for pid in pool]}
        for gw in range(5, 10)
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/bootstrap-static/":
            return httpx.Response(200, json=bootstrap)
        if path == "/api/fixtures/":
            return httpx.Response(200, json=fixtures)
        if path.startswith("/api/event/") and path.endswith("/live/"):
            gw = int(path.split("/")[3])
            return httpx.Response(200, json=live.get(gw, {"elements": []}))
        raise AssertionError(f"unexpected path requested: {path}")

    return FplClient(http=httpx.Client(transport=httpx.MockTransport(handler)), base_url=BASE_URL)


def _http(status: int) -> httpx.Client:
    """A third-party HTTP client that fails every request with `status` - stands in
    for FPL Copilot's page being unreachable, with no real network use."""
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status)))


def _fail(self, gameweeks):
    raise SourceError("boom")


def test_consensus_skips_failing_copilot_and_warns(capsys):
    pool = make_pool()
    client = _client(pool)

    preds = fetch_predictions("consensus", range(10, 11), client=client, http=_http(404))

    assert len(preds) == len(pool)
    assert all(p.gameweek == 10 and p.xp == 2.0 for p in preds)
    err = capsys.readouterr().err
    assert "warning" in err and "FPL Copilot" in err


def test_consensus_skips_failing_copilot_on_server_error():
    pool = make_pool()
    client = _client(pool)

    preds = fetch_predictions("consensus", range(10, 11), client=client, http=_http(500))

    assert len(preds) == len(pool)


def test_consensus_raises_when_all_sources_fail(monkeypatch, capsys):
    pool = make_pool()
    client = _client(pool)

    monkeypatch.setattr(FplOfficial, "fetch", _fail)
    monkeypatch.setattr(RecentForm, "fetch", _fail)

    with pytest.raises(SourceError, match="no prediction sources available"):
        fetch_predictions("consensus", range(10, 11), client=client, http=_http(404))

    assert capsys.readouterr().err.count("warning") == 3


def test_consensus_drops_gameweeks_only_partial_sources_cover(monkeypatch):
    pool = make_pool()
    client = _client(pool)

    def official_fetch(self, gameweeks):
        return [Prediction(player_id=pid, gameweek=10, xp=2.0, play_prob=None) for pid in pool]

    def copilot_fetch(self, gameweeks):
        return [
            Prediction(player_id=pid, gameweek=gw, xp=3.0, play_prob=None)
            for pid in pool
            for gw in range(10, 16)
        ]

    monkeypatch.setattr(FplOfficial, "fetch", official_fetch)
    monkeypatch.setattr(RecentForm, "fetch", _fail)
    monkeypatch.setattr(FplCopilot, "fetch", copilot_fetch)

    preds = fetch_predictions("consensus", range(10, 16), client=client, http=_http(404))

    assert coverage(preds) == {10}


def test_consensus_needs_a_full_source(monkeypatch):
    pool = make_pool()
    client = _client(pool)

    def copilot_fetch(self, gameweeks):
        return [Prediction(player_id=next(iter(pool)), gameweek=10, xp=3.0, play_prob=None)]

    monkeypatch.setattr(FplOfficial, "fetch", _fail)
    monkeypatch.setattr(RecentForm, "fetch", _fail)
    monkeypatch.setattr(FplCopilot, "fetch", copilot_fetch)

    with pytest.raises(SourceError, match="no full-coverage prediction source available"):
        fetch_predictions("consensus", range(10, 11), client=client, http=_http(404))


def test_recent_form_selectable():
    pool = make_pool()
    client = _client(pool)

    preds = fetch_predictions("recent_form", range(10, 11), client=client, http=_http(404))

    assert len(preds) == len(pool)
    assert all(p.gameweek == 10 and p.xp == 2.0 and p.play_prob == 1.0 for p in preds)


def test_consensus_skips_recent_form_failing_for_real(capsys):
    """Recent form fails on malformed live data (not monkeypatched): consensus
    should still return the other sources' predictions, with a warning."""
    pool = make_pool()
    bootstrap = make_bootstrap(pool, gw_next=10)
    team_ids = {p.team_id for p in pool.values()}
    fixtures = [
        {"event": gw, "team_h": team_id, "team_a": 99} for team_id in team_ids for gw in range(5, 11)
    ]
    live_bad = {gw: {"elements": [{"id": pid} for pid in pool]} for gw in range(5, 10)}  # no "stats"

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/bootstrap-static/":
            return httpx.Response(200, json=bootstrap)
        if path == "/api/fixtures/":
            return httpx.Response(200, json=fixtures)
        if path.startswith("/api/event/") and path.endswith("/live/"):
            gw = int(path.split("/")[3])
            return httpx.Response(200, json=live_bad.get(gw, {"elements": []}))
        raise AssertionError(f"unexpected path requested: {path}")

    client = FplClient(http=httpx.Client(transport=httpx.MockTransport(handler)), base_url=BASE_URL)

    preds = fetch_predictions("consensus", range(10, 11), client=client, http=_http(404))

    assert len(preds) == len(pool)
    assert all(p.gameweek == 10 and p.xp == 2.0 for p in preds)  # from FplOfficial's ep_next
    err = capsys.readouterr().err
    assert "warning" in err and "Recent form" in err
