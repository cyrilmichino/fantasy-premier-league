import json
from pathlib import Path

import httpx
import pytest

from fpl_solver.domain import Prediction
from fpl_solver.fpl_api import FplClient
from fpl_solver.sources.base import SourceError, coverage
from fpl_solver.sources.fpl_copilot import FplCopilot
from fpl_solver.sources.fpl_official import FplOfficial
from fpl_solver.sources.pundit import Pundit
from fpl_solver.sources.recent_form import RecentForm
from fpl_solver.sources.registry import fetch_predictions
from tests.factories import make_bootstrap, make_pool

BASE_URL = "https://example.com/api/"

_PUNDIT_FIXTURE = Path(__file__).parent / "fixtures" / "pundit_records.json"
_FPL_FORM_FIXTURE = Path(__file__).parent / "fixtures" / "fpl_form_sample.csv"


def _pundit_records() -> list[dict]:
    return json.loads(_PUNDIT_FIXTURE.read_text())


def _flight_html(records: list[dict]) -> str:
    """A minimal page embedding a Next.js RSC flight payload shaped like
    `tests/test_pundit.py`'s own helper - good enough to drive `Pundit.fetch`
    through the registry rather than unit-testing its parsing again."""
    payload = json.dumps({"rows": records})
    escaped = json.dumps(payload)[1:-1]
    return f'<html><body><script>self.__next_f.push([1,"{escaped}"])</script></body></html>'


def _client(pool, *, codes: dict[int, int] | None = None) -> FplClient:
    """An FPL client whose bootstrap/fixtures/live data make `RecentForm`
    succeed with a flat 2.0 xp per player (same as `FplOfficial`'s default
    `ep_next`), so adding it to consensus doesn't change any xp already
    asserted by tests that predate it. `codes` adds a `code` field (Pundit's
    `player_code`) to the named elements, for tests that select `pundit`."""
    bootstrap = make_bootstrap(pool, gw_next=10)
    codes = codes or {}
    for element in bootstrap["elements"]:
        element["code"] = codes.get(element["id"], element["id"])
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

    assert capsys.readouterr().err.count("warning") == 5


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
    for element in bootstrap["elements"]:
        element["code"] = element["id"]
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


def test_pundit_selectable():
    pool = make_pool()
    records = _pundit_records()
    distinct_codes = sorted({r["player_code"] for r in records})
    pundit_ids = list(pool)[: len(distinct_codes)]
    client = _client(pool, codes=dict(zip(pundit_ids, distinct_codes)))
    http = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text=_flight_html(records)))
    )

    preds = fetch_predictions("pundit", range(17, 23), client=client, http=http)

    assert preds
    assert coverage(preds) <= set(range(17, 23))
    assert {p.player_id for p in preds} <= set(pundit_ids)


def test_fpl_form_selectable():
    pool = make_pool(teams=45)  # ids up to 675, covers the fixture's ids up to 664
    fixture_text = _FPL_FORM_FIXTURE.read_text()
    client = _client(pool)
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=fixture_text)))

    preds = fetch_predictions("fpl_form", range(17, 19), client=client, http=http)

    assert preds
    assert coverage(preds) == {17, 18}


def test_consensus_averages_all_five(monkeypatch):
    """All five inputs succeed: FPL official and recent form cover GW10, Pundit
    covers GW17-22, FPL Form covers GW17-18, and FPL Copilot (monkeypatched,
    same as the other consensus tests - no fixture of its own is needed here)
    contributes a partial GW10 prediction. `full_coverage` is the union of the
    full sources' coverage, so the result spans every gameweek any of them
    covers, each averaged from whichever sources actually produced it."""
    pool = make_pool(teams=45)
    pundit_records = _pundit_records()
    distinct_codes = sorted({r["player_code"] for r in pundit_records})
    pundit_ids = list(pool)[: len(distinct_codes)]
    client = _client(pool, codes=dict(zip(pundit_ids, distinct_codes)))

    pundit_html = _flight_html(pundit_records)
    fpl_form_text = _FPL_FORM_FIXTURE.read_text()

    def http_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and str(request.url) == Pundit.url:
            return httpx.Response(200, text=pundit_html)
        if request.method == "POST" and str(request.url) == "https://www.fplform.com/export-fpl-form-data.php":
            return httpx.Response(200, text=fpl_form_text)
        raise AssertionError(f"unexpected request: {request.method} {request.url}")

    def copilot_fetch(self, gameweeks):
        return [Prediction(player_id=next(iter(pool)), gameweek=10, xp=5.0, play_prob=1.0)]

    monkeypatch.setattr(FplCopilot, "fetch", copilot_fetch)

    http = httpx.Client(transport=httpx.MockTransport(http_handler))
    preds = fetch_predictions("consensus", range(10, 23), client=client, http=http)

    assert coverage(preds) == {10, 17, 18, 19, 20, 21, 22}
