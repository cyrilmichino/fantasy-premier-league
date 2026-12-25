import json
from pathlib import Path

import httpx
import pytest

from fpl_solver.sources.base import SourceError
from fpl_solver.sources.pundit import Pundit, parse_pundit_records

_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "pundit_records.json"


def _fixture_records() -> list[dict]:
    return json.loads(_FIXTURE_PATH.read_text())


def _code_to_id(records: list[dict]) -> dict[int, int]:
    """One id per distinct player_code in `records`, in first-seen order -
    mirrors `{e["code"]: e["id"] for e in bootstrap["elements"]}` built from
    a bootstrap that is guaranteed to know every one of these players."""
    codes = dict.fromkeys(r["player_code"] for r in records)
    return {code: index for index, code in enumerate(codes, start=1)}


def _bootstrap_for(code_to_id: dict[int, int]) -> dict:
    return {"elements": [{"code": code, "id": player_id} for code, player_id in code_to_id.items()]}


def _record(gw: int, player_code: int, points: float, start_pct: float, **overrides) -> dict:
    record = {
        "gw": gw,
        "player_code": player_code,
        "web_name": "Someone",
        "predicted_points": str(points),
        "predicted_points_start": str(round(points * start_pct / 100, 3)),
        "start_pct": f"{start_pct:.2f}",
        "fixture_count": 1,
        "team_short": "ABC",
    }
    record.update(overrides)
    return record


def _flight_html(records: list[dict]) -> str:
    """A minimal page embedding a Next.js RSC flight payload shaped like the
    real fantasyfootballpundit.com/fpl-points-predictor/ response: a
    `self.__next_f.push([1, "..."])` call whose decoded string contains the
    per-(gameweek, player) records directly, each starting `{"gw":<n>,
    "player_code":<n>,...}`."""
    payload = json.dumps({"rows": records})
    escaped = json.dumps(payload)[1:-1]
    return f'<html><body><script>self.__next_f.push([1,"{escaped}"])</script></body></html>'


def test_parse_uses_weighted_points_and_start_pct():
    records = _fixture_records()
    haaland_gw17 = next(r for r in records if r["web_name"] == "Haaland" and r["gw"] == 17)
    code_to_id = _code_to_id(records)

    predictions, unmatched = parse_pundit_records(records, code_to_id)

    haaland_id = code_to_id[haaland_gw17["player_code"]]
    prediction = next(p for p in predictions if p.player_id == haaland_id and p.gameweek == 17)

    assert prediction.xp == float(haaland_gw17["predicted_points_start"])
    assert prediction.play_prob == float(haaland_gw17["start_pct"]) / 100
    assert unmatched == 0


def test_maps_by_fpl_code():
    records = _fixture_records()
    code_to_id = _code_to_id(records)

    predictions, _ = parse_pundit_records(records, code_to_id)

    seen_ids = {p.player_id for p in predictions}
    assert seen_ids == set(code_to_id.values())


def test_duplicate_rows_summed():
    records = [
        _record(17, 111, points=4.0, start_pct=50.0),
        _record(17, 111, points=6.0, start_pct=80.0),
    ]
    code_to_id = {111: 1}

    predictions, unmatched = parse_pundit_records(records, code_to_id)

    assert len(predictions) == 1
    prediction = predictions[0]
    assert prediction.player_id == 1
    assert prediction.gameweek == 17
    assert prediction.xp == pytest.approx(2.0 + 4.8)
    assert prediction.play_prob == pytest.approx(0.8)
    assert unmatched == 0


def test_exact_duplicate_record_counted_once():
    """The same record appearing twice (e.g. a repeated flight chunk) must
    not be double-summed, unlike two genuinely distinct rows for one
    player/gameweek (a double gameweek), which still get combined."""
    record = _record(17, 111, points=4.0, start_pct=50.0)
    code_to_id = {111: 1}

    predictions, unmatched = parse_pundit_records([record, dict(record)], code_to_id)

    assert len(predictions) == 1
    prediction = predictions[0]
    assert prediction.xp == pytest.approx(2.0)
    assert prediction.play_prob == pytest.approx(0.5)
    assert unmatched == 0


def test_fetch_from_flight_html():
    records = _fixture_records()
    code_to_id = _code_to_id(records)
    html = _flight_html(records)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    http = httpx.Client(transport=transport)

    source = Pundit(http, _bootstrap_for(code_to_id))
    predictions = source.fetch(range(17, 19))

    assert {p.gameweek for p in predictions} == {17, 18}
    assert predictions
    assert all(p.player_id in code_to_id.values() for p in predictions)


def test_pundit_attributes():
    source = Pundit(
        httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
        {"elements": []},
    )
    assert source.id == "pundit"
    assert source.name == "Fantasy Football Pundit"
    assert source.url == "https://www.fantasyfootballpundit.com/fpl-points-predictor/"
    assert source.full is True


def test_fetch_raises_source_error_on_http_failure():
    transport = httpx.MockTransport(lambda request: httpx.Response(500))
    http = httpx.Client(transport=transport)

    source = Pundit(http, {"elements": []})

    with pytest.raises(SourceError):
        source.fetch(range(17, 20))


def test_fetch_raises_source_error_when_no_records_found():
    html = "<html><body>no data here</body></html>"
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    http = httpx.Client(transport=transport)

    source = Pundit(http, {"elements": []})

    with pytest.raises(SourceError):
        source.fetch(range(17, 20))


def test_fetch_raises_source_error_on_malformed_record():
    broken = {"gw": 17, "player_code": 111, "web_name": "Someone"}  # no predicted_points_start
    html = _flight_html([broken])
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    http = httpx.Client(transport=transport)

    source = Pundit(http, _bootstrap_for({111: 1}))

    with pytest.raises(SourceError):
        source.fetch(range(17, 18))


def test_fetch_tolerates_two_unmatched_of_30_rows():
    total, unmatched = 30, 2
    records = [_record(17, code, points=5.0, start_pct=90.0) for code in range(1, total + 1)]
    html = _flight_html(records)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    http = httpx.Client(transport=transport)

    known_codes = range(unmatched + 1, total + 1)
    code_to_id = {code: code for code in known_codes}

    source = Pundit(http, _bootstrap_for(code_to_id))
    predictions = source.fetch(range(17, 18))

    assert len({p.player_id for p in predictions}) == total - unmatched


def test_fetch_raises_source_error_on_three_unmatched_of_30_rows():
    total, unmatched = 30, 3
    records = [_record(17, code, points=5.0, start_pct=90.0) for code in range(1, total + 1)]
    html = _flight_html(records)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    http = httpx.Client(transport=transport)

    known_codes = range(unmatched + 1, total + 1)
    code_to_id = {code: code for code in known_codes}

    source = Pundit(http, _bootstrap_for(code_to_id))

    with pytest.raises(SourceError):
        source.fetch(range(17, 18))
