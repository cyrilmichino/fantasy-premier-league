"""FPL Form expected-points source, as a `PredictionSource`.

Spike findings (25 Dec 2026)
----------------------------
`robots.txt` (https://www.fplform.com/robots.txt) reads:

    User-agent: *
    Disallow: /ajax/
    Disallow: /calcs-and-utilities/
    Disallow: /css/
    Disallow: /fonts/
    Disallow: /inc/
    Disallow: /phpmyadmin/
    Disallow: /cron-log.html
    Disallow: /update-log.html
    Disallow: /load-fpl-squad-private.php
    Disallow: /phpinfo.php

Neither `/fpl-predicted-points` nor `/export-fpl-form-data` (and its form
target `/export-fpl-form-data.php`) is covered by any `Disallow` line.

`GET /fpl-predicted-points` does render the whole "Predicted Points" table
server-side in plain HTML - no `/ajax/` call or login needed to read it -
but the site also exposes the exact same numbers through its own "Export
FPL Form Data" page: a plain `POST export-fpl-form-data.php` with
`firstgw`/`lastgw`/`all=1` (no session beyond the anonymous `PHPSESSID`
cookie any GET already sets) returns a CSV. That CSV is what this adapter
reads, since it's far easier to parse reliably than the HTML table, and its
column scheme matches the 2024-25 export exactly:

    ID,Name,Team,Pos,Price,{gw}_pts_no_prob,{gw}_prob,{gw}_with_prob,...

Field mapping: `{gw}_with_prob` is `xp` (confirmed ==
`{gw}_pts_no_prob * {gw}_prob}`, e.g. Raya GW17 3.57496 x 0.94087 =
3.36357); `{gw}_prob` ("probability that the player will play at all in
the next match") is `play_prob`. `ID` matched 686/686 FPL element ids from
a same-day `bootstrap-static` with names agreeing, so `ID` *is* the FPL
element id - no name/team matcher needed.

Horizon: one POST covers the entire rest of the season in one response
(GW17-GW38 came back together on 25 Dec 2026); `fetch()` requests exactly
the given `gameweeks` range each time, so callers control the window.

Coverage: all 686 rows in that response matched a current `bootstrap-static`
element (zero-valued rows for players not yet appearing this season, e.g. a
third-choice keeper, are still present) - `full = True`.

FPL Form's terms (https://www.fplform.com/export-fpl-form-data) say this
data "may be exported for personal use ... You may not share the files or
publish the data" - accepted here for this personal tool; the owner will
seek FPL Form's permission before any public launch.
"""

from __future__ import annotations

import csv
import io
import re

import httpx

from fpl_solver.domain import Prediction
from fpl_solver.sources.base import SourceError

_EXPORT_URL = "https://www.fplform.com/export-fpl-form-data.php"

_WITH_PROB_RE = re.compile(r"^(\d+)_with_prob$")

_UNMATCHED_THRESHOLD = 0.05


def parse_fpl_form_csv(text: str, valid_ids: set[int]) -> tuple[list[Prediction], int, int]:
    """Parse an FPL Form export CSV into `Prediction`s.

    `ID` is the FPL element id directly, checked against `valid_ids`
    (built from `bootstrap-static`); a row whose id isn't known is dropped
    and counted as unmatched rather than raising. Returns
    `(predictions, unmatched_rows, total_rows)` - callers decide how many
    unmatched rows is too many. A blank `{gw}_with_prob`/`{gw}_prob` cell
    (a gameweek outside that player's window, e.g. a blank/double
    gameweek) just means that (player, gameweek) point is skipped, not
    malformed data. A genuinely malformed row (missing field, or a
    non-blank value that isn't numeric) raises `KeyError`/`ValueError`,
    left to the caller to turn into a `SourceError`.

    shortcut: the real export response leads with a UTF-8 BOM (not present
    in the fixture this was first built against), which would otherwise
    glue itself onto the `ID` header and make every row look malformed;
    stripped here rather than upgrading to `csv.Sniffer` or similar.
    """
    reader = csv.DictReader(io.StringIO(text.removeprefix("﻿")))
    gw_columns = sorted(
        int(m.group(1)) for name in (reader.fieldnames or []) if (m := _WITH_PROB_RE.match(name))
    )
    if not gw_columns:
        raise ValueError("no gameweek columns in FPL Form export")

    predictions: list[Prediction] = []
    unmatched = 0
    total_rows = 0

    for row in reader:
        total_rows += 1
        player_id = int(row["ID"])
        if player_id not in valid_ids:
            unmatched += 1
            continue

        for gw in gw_columns:
            xp_raw = row[f"{gw}_with_prob"]
            prob_raw = row[f"{gw}_prob"]
            if xp_raw.strip() == "" or prob_raw.strip() == "":
                continue
            predictions.append(
                Prediction(
                    player_id=player_id,
                    gameweek=gw,
                    xp=float(xp_raw),
                    play_prob=float(prob_raw),
                )
            )

    return predictions, unmatched, total_rows


class FplForm:
    id = "fpl_form"
    name = "FPL Form"
    url = "https://www.fplform.com/fpl-predicted-points"
    full = True

    def __init__(self, http: httpx.Client, bootstrap: dict) -> None:
        self._http = http
        self._valid_ids = {e["id"] for e in bootstrap["elements"]}

    def fetch(self, gameweeks: range) -> list[Prediction]:
        gws = list(gameweeks)
        if not gws:
            return []

        try:
            response = self._http.post(
                _EXPORT_URL,
                data={"firstgw": min(gws), "lastgw": max(gws), "all": 1, "submit": "submit"},
            )
        except httpx.RequestError as exc:
            raise SourceError(f"request failed fetching {_EXPORT_URL}") from exc

        if not (200 <= response.status_code < 300):
            raise SourceError(f"{response.status_code} fetching {_EXPORT_URL}")

        try:
            predictions, unmatched, total_rows = parse_fpl_form_csv(
                response.text, self._valid_ids
            )
        except (KeyError, ValueError) as exc:
            raise SourceError(f"malformed row from {_EXPORT_URL}") from exc

        if total_rows == 0:
            raise SourceError(f"no records found from {_EXPORT_URL}")

        threshold = max(2, total_rows * _UNMATCHED_THRESHOLD)
        if unmatched > threshold:
            raise SourceError(
                f"too many unmatched ids from {_EXPORT_URL}: {unmatched}/{total_rows}"
            )

        return [p for p in predictions if p.gameweek in gameweeks]
