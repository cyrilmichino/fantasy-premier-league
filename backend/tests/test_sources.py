from urllib.parse import parse_qs

import httpx
import pytest

from fpl_solver.domain import Prediction
from fpl_solver.sources.base import SourceError, coverage, fetch_text
from fpl_solver.sources.consensus import consensus
from fpl_solver.sources.fpl_official import FplOfficial
from tests.factories import make_bootstrap, make_pool

# --- fetch_text (finding 9: shared HTTP error mapping) --------------------


def test_fetch_text_returns_body_on_2xx():
    transport = httpx.MockTransport(lambda r: httpx.Response(200, text="hello"))
    http = httpx.Client(transport=transport)
    assert fetch_text(http, "https://example.com") == "hello"


def test_fetch_text_raises_source_error_on_non_2xx():
    transport = httpx.MockTransport(lambda r: httpx.Response(404))
    http = httpx.Client(transport=transport)
    with pytest.raises(SourceError):
        fetch_text(http, "https://example.com")


def test_fetch_text_raises_source_error_on_request_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError):
        fetch_text(http, "https://example.com")


def test_fetch_text_post_sends_method_and_form_data():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["body"] = parse_qs(request.content.decode())
        return httpx.Response(200, text="ok")

    http = httpx.Client(transport=httpx.MockTransport(handler))
    result = fetch_text(http, "https://example.com", method="POST", data={"a": 1})

    assert result == "ok"
    assert captured["method"] == "POST"
    assert captured["body"]["a"] == ["1"]


def test_fetch_text_post_raises_source_error_on_non_2xx():
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(SourceError):
        fetch_text(http, "https://example.com", method="POST", data={"a": 1})


def test_official_only_covers_next_gw():
    preds = FplOfficial(make_bootstrap(make_pool()), next_gw=10).fetch(range(10, 15))
    assert coverage(preds) == {10} and preds[0].xp == 2.0


def test_official_outside_requested_gameweeks_returns_empty():
    preds = FplOfficial(make_bootstrap(make_pool()), next_gw=10).fetch(range(11, 15))
    assert preds == []


def test_official_play_prob_is_none():
    preds = FplOfficial(make_bootstrap(make_pool()), next_gw=10).fetch(range(10, 11))
    assert all(p.play_prob is None for p in preds)


def test_official_skips_null_ep_next():
    pool = make_pool()
    bootstrap = make_bootstrap(pool)
    bootstrap["elements"][0]["ep_next"] = None
    preds = FplOfficial(bootstrap, next_gw=10).fetch(range(10, 11))
    assert all(p.player_id != 1 for p in preds)
    assert len(preds) == len(pool) - 1


def test_official_attributes():
    source = FplOfficial(make_bootstrap(make_pool()), next_gw=10)
    assert source.id == "fpl_official"
    assert source.name == "FPL official"
    assert source.url == "https://fantasy.premierleague.com"


def test_official_skips_non_player_elements():
    pool = make_pool()
    bootstrap = make_bootstrap(pool)
    bootstrap["elements"][0]["element_type"] = 5
    preds = FplOfficial(bootstrap, next_gw=10).fetch(range(10, 11))
    assert all(p.player_id != 1 for p in preds)
    assert len(preds) == len(pool) - 1


def test_consensus_averages_only_covering_sources():
    a = [Prediction(1, 10, 4.0, None), Prediction(1, 11, 6.0, 0.9)]
    b = [Prediction(1, 10, 2.0, 0.5)]
    out = {(p.player_id, p.gameweek): p for p in consensus({"a": a, "b": b})}
    assert out[(1, 10)].xp == 3.0 and out[(1, 10)].play_prob == 0.5
    assert out[(1, 11)].xp == 6.0


def test_consensus_play_prob_none_when_all_sources_none():
    a = [Prediction(1, 10, 4.0, None)]
    b = [Prediction(1, 10, 2.0, None)]
    out = {(p.player_id, p.gameweek): p for p in consensus({"a": a, "b": b})}
    assert out[(1, 10)].play_prob is None


def test_coverage_returns_distinct_gameweeks():
    preds = [
        Prediction(1, 10, 1.0, None),
        Prediction(2, 10, 1.0, None),
        Prediction(1, 11, 1.0, None),
    ]
    assert coverage(preds) == {10, 11}
