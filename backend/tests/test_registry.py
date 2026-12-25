import httpx
import pytest

from fpl_solver.fpl_api import FplClient
from fpl_solver.sources.base import SourceError
from fpl_solver.sources.fpl_official import FplOfficial
from fpl_solver.sources.registry import fetch_predictions
from tests.factories import make_bootstrap, make_pool

BASE_URL = "https://example.com/api/"


def _client(pool) -> FplClient:
    bootstrap = make_bootstrap(pool, gw_next=10)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/bootstrap-static/":
            return httpx.Response(200, json=bootstrap)
        raise AssertionError(f"unexpected path requested: {request.url.path}")

    return FplClient(http=httpx.Client(transport=httpx.MockTransport(handler)), base_url=BASE_URL)


def _http(status: int) -> httpx.Client:
    """A third-party HTTP client that fails every request with `status` - stands in
    for FPL Copilot's page being unreachable, with no real network use."""
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status)))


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

    def fail(self, gameweeks):
        raise SourceError("boom")

    monkeypatch.setattr(FplOfficial, "fetch", fail)

    with pytest.raises(SourceError, match="no prediction sources available"):
        fetch_predictions("consensus", range(10, 11), client=client, http=_http(404))

    assert capsys.readouterr().err.count("warning") == 2
