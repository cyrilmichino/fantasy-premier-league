import csv
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from fpl_solver.sources.base import SourceError
from fpl_solver.sources.fpl_form import FplForm, parse_fpl_form_csv

_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "fpl_form_sample.csv"


def _fixture_text() -> str:
    return _FIXTURE_PATH.read_text()


def _fixture_rows() -> list[dict]:
    with _FIXTURE_PATH.open() as f:
        return list(csv.DictReader(f))


def _valid_ids_from_fixture() -> set[int]:
    return {int(row["ID"]) for row in _fixture_rows()}


def _bootstrap_for(ids: set[int]) -> dict:
    return {"elements": [{"id": i} for i in ids]}


def _csv_response(text: str) -> httpx.Response:
    return httpx.Response(200, text=text)


def test_parses_exact_xp_and_play_prob_for_two_gameweeks():
    rows = _fixture_rows()
    raya = next(r for r in rows if r["Name"] == "Raya")
    valid_ids = _valid_ids_from_fixture()

    predictions, unmatched, total_rows = parse_fpl_form_csv(_fixture_text(), valid_ids)

    by_gw = {p.gameweek: p for p in predictions if p.player_id == int(raya["ID"])}
    assert by_gw[17].xp == float(raya["17_with_prob"])
    assert by_gw[17].play_prob == float(raya["17_prob"])
    assert by_gw[18].xp == float(raya["18_with_prob"])
    assert by_gw[18].play_prob == float(raya["18_prob"])
    assert unmatched == 0
    assert total_rows == len(rows)


def test_maps_by_fpl_element_id():
    valid_ids = _valid_ids_from_fixture()

    predictions, unmatched, _ = parse_fpl_form_csv(_fixture_text(), valid_ids)

    seen_ids = {p.player_id for p in predictions}
    assert seen_ids == valid_ids
    assert unmatched == 0


def test_unmatched_id_dropped_and_counted():
    rows = _fixture_rows()
    valid_ids = _valid_ids_from_fixture()
    valid_ids.discard(int(rows[0]["ID"]))

    predictions, unmatched, total_rows = parse_fpl_form_csv(_fixture_text(), valid_ids)

    assert unmatched == 1
    assert total_rows == len(rows)
    assert int(rows[0]["ID"]) not in {p.player_id for p in predictions}


def test_leading_bom_is_stripped():
    """The real export response leads with a UTF-8 BOM (discovered via a live
    smoke run, not present in the fixture) - without stripping it, it glues
    onto `ID` and every row looks malformed."""
    text = "﻿" + (
        "ID,Name,Team,Pos,Price,17_pts_no_prob,17_prob,17_with_prob\n"
        "1,Raya,ARS,GK,6.2,3.57,0.94,3.36\n"
    )

    predictions, unmatched, total_rows = parse_fpl_form_csv(text, {1})

    assert unmatched == 0
    assert total_rows == 1
    assert predictions[0].player_id == 1


def test_malformed_row_raises_value_error():
    broken = "ID,Name,Team,Pos,Price,17_pts_no_prob,17_prob,17_with_prob\n1,Raya,ARS,GK,6.2,x,0.9,y\n"

    with pytest.raises(ValueError):
        parse_fpl_form_csv(broken, {1})


def test_blank_with_prob_cell_skips_only_that_gameweek():
    text = (
        "ID,Name,Team,Pos,Price,"
        "17_pts_no_prob,17_prob,17_with_prob,18_pts_no_prob,18_prob,18_with_prob\n"
        "1,Raya,ARS,GK,6.2,3.57,0.94,,3.76,0.94,3.54\n"
    )

    predictions, unmatched, total_rows = parse_fpl_form_csv(text, {1})

    by_gw = {p.gameweek: p for p in predictions}
    assert 17 not in by_gw
    assert by_gw[18].xp == 3.54
    assert by_gw[18].play_prob == 0.94
    assert unmatched == 0
    assert total_rows == 1


def test_non_numeric_value_raises_value_error():
    text = (
        "ID,Name,Team,Pos,Price,17_pts_no_prob,17_prob,17_with_prob\n"
        "1,Raya,ARS,GK,6.2,3.57,0.94,abc\n"
    )

    with pytest.raises(ValueError):
        parse_fpl_form_csv(text, {1})


def test_no_gw_columns_raises_value_error():
    no_gw_cols = "ID,Name,Team,Pos,Price\n1,Raya,ARS,GK,6.2\n"

    with pytest.raises(ValueError):
        parse_fpl_form_csv(no_gw_cols, {1})


def test_fpl_form_attributes():
    source = FplForm(
        httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
        {"elements": []},
    )
    assert source.id == "fpl_form"
    assert source.name == "FPL Form"
    assert source.url == "https://www.fplform.com/fpl-predicted-points"
    assert source.full is True


def test_fetch_posts_firstgw_lastgw_and_all_flag():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["body"] = parse_qs(request.content.decode())
        return _csv_response(_fixture_text())

    transport = httpx.MockTransport(handler)
    http = httpx.Client(transport=transport)
    valid_ids = _valid_ids_from_fixture()

    source = FplForm(http, _bootstrap_for(valid_ids))
    predictions = source.fetch(range(17, 19))

    assert captured["method"] == "POST"
    assert captured["url"] == "https://www.fplform.com/export-fpl-form-data.php"
    assert captured["body"]["firstgw"] == ["17"]
    assert captured["body"]["lastgw"] == ["18"]
    assert captured["body"]["all"] == ["1"]
    assert {p.gameweek for p in predictions} == {17, 18}
    assert predictions


def test_fetch_filters_to_requested_gameweeks():
    transport = httpx.MockTransport(lambda request: _csv_response(_fixture_text()))
    http = httpx.Client(transport=transport)
    valid_ids = _valid_ids_from_fixture()

    source = FplForm(http, _bootstrap_for(valid_ids))
    predictions = source.fetch(range(17, 18))

    assert {p.gameweek for p in predictions} == {17}


def test_fetch_raises_source_error_on_http_failure():
    transport = httpx.MockTransport(lambda request: httpx.Response(500))
    http = httpx.Client(transport=transport)

    source = FplForm(http, {"elements": []})

    with pytest.raises(SourceError):
        source.fetch(range(17, 20))


def test_fetch_raises_source_error_when_no_rows_found():
    empty = "ID,Name,Team,Pos,Price,17_pts_no_prob,17_prob,17_with_prob\n"
    transport = httpx.MockTransport(lambda request: _csv_response(empty))
    http = httpx.Client(transport=transport)

    source = FplForm(http, {"elements": []})

    with pytest.raises(SourceError):
        source.fetch(range(17, 18))


def test_fetch_raises_source_error_on_malformed_csv():
    broken = "ID,Name,Team,Pos,Price,17_pts_no_prob,17_prob,17_with_prob\n1,Raya,ARS,GK,6.2,x,0.9,y\n"
    transport = httpx.MockTransport(lambda request: _csv_response(broken))
    http = httpx.Client(transport=transport)

    source = FplForm(http, {"elements": [{"id": 1}]})

    with pytest.raises(SourceError):
        source.fetch(range(17, 18))


def test_fetch_raises_source_error_on_truncated_row():
    """A short row leaves `DictReader` filling the missing trailing cells
    (here, every gw column) with `None` rather than an empty string - that
    used to raise an uncaught `AttributeError`/`TypeError` from
    `None.strip()`/`int(None)` instead of a `SourceError`."""
    truncated = (
        "ID,Name,Team,Pos,Price,17_pts_no_prob,17_prob,17_with_prob\n5,X,ARS,MID,50\n"
    )
    transport = httpx.MockTransport(lambda request: _csv_response(truncated))
    http = httpx.Client(transport=transport)

    source = FplForm(http, {"elements": [{"id": 5}]})

    with pytest.raises(SourceError):
        source.fetch(range(17, 18))


def test_fetch_tolerates_two_unmatched_of_30_rows():
    rows = _fixture_rows()
    assert len(rows) == 30
    known_ids = {int(r["ID"]) for r in rows[2:]}

    transport = httpx.MockTransport(lambda request: _csv_response(_fixture_text()))
    http = httpx.Client(transport=transport)

    source = FplForm(http, _bootstrap_for(known_ids))
    predictions = source.fetch(range(17, 19))

    assert len({p.player_id for p in predictions}) == len(known_ids)


def test_fetch_raises_source_error_on_three_unmatched_of_30_rows():
    rows = _fixture_rows()
    assert len(rows) == 30
    known_ids = {int(r["ID"]) for r in rows[3:]}

    transport = httpx.MockTransport(lambda request: _csv_response(_fixture_text()))
    http = httpx.Client(transport=transport)

    source = FplForm(http, _bootstrap_for(known_ids))

    with pytest.raises(SourceError):
        source.fetch(range(17, 19))
