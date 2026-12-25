"""FPL Copilot expected-points source, as a `PredictionSource`.

Spike findings (24-25 Dec 2026)
--------------------------------
Page checked: https://fplcopilot.com/expected-points (plain GET, no login, no
sign-up wall). `robots.txt` (https://fplcopilot.com/robots.txt) reads:

    User-agent: *
    Allow: /
    Disallow: /api/
    Disallow: /profile/
    Disallow: /checkout/
    Disallow: /admin/
    Disallow: /creators
    Disallow: /login
    Disallow: /signup
    Disallow: /forgot-password
    Disallow: /reset-password
    Disallow: /verify-email

`/expected-points` isn't covered by any `Disallow` line, so fetching it is
permitted. (The site's terms page could not be reviewed in this session: the
request was blocked by this sandbox's own tooling policy, unrelated to the
site itself.)

There is no separate CSV *endpoint*. The page's "Download CSV" button
(confirmed by reading `_next/static/chunks/app/expected-points/page-*.js`,
a public static asset of the same page) builds the CSV **entirely in the
browser** from data already on the page — `Blob` + `URL.createObjectURL` +
a synthetic `<a>` click — with no network request at click time. The data it
formats is the same data the page's table is rendered from, which Next.js
embeds directly in the server-rendered HTML as an RSC "flight" payload
(`self.__next_f.push([1, "...\"seed\":{\"players\":[...]}..."])`). So the
full projections table (and everything the CSV would contain) is already
present in the HTML response to a plain `GET /expected-points` — no call to
the disallowed `/api/` path is needed to read it, and none is made here.

Reverse-engineered CSV column scheme (from the same JS, matching exactly what
a visitor's "Download CSV" click produces):

    fpl_id,name,team,position,price,gw{N}_xmins,gw{N}_xpts,...

- `fpl_id`, `price`: present but unused here. Matching goes through name/team
  (Task 7's `match_players`) for consistency with every other source, rather
  than trusting a foreign id to line up with our own bootstrap ids.
- `name`: player web name (e.g. "Haaland", "B.Fernandes").
- `team`: standard 3-letter FPL short code (e.g. "MCI"), which is exactly
  what `team_aliases()` keys on.
- `position`: already `GK`/`DEF`/`MID`/`FWD` (no goalkeepers happened to
  appear in the captured sample, but the label scheme matches our `Position`
  type directly — `_map_position` below still validates/normalises this
  defensively rather than trusting it blindly).
- `gw{N}_xpts`: the expected-points projection for gameweek `N` -> `xp`.
- `gw{N}_xmins`: projected minutes for gameweek `N`. The CSV has no play
  probability column, so per the minutes-only decision:
  `play_prob = min(minutes / 90, 1.0)`.

Anonymous, no-sign-up access exposes **25** players (apparently the top 25 by
projected total points over the window), not "every player" as the page's
own marketing copy claims — that fuller table requires a logged-in session.
The brief asked for the first 30 captured data rows; only 25 real rows exist
at this access level, so `tests/fixtures/fpl_copilot_sample.csv` holds all 25
real rows (captured 25 Dec 2026, next deadline GW17) rather than padding to
30 with invented data. The gameweek columns present were GW17-GW26.

`FplCopilot.fetch()` reflects this: it `GET`s the public page (`self.url`)
and extracts the same embedded JSON a browser already has. From there, both
`fetch()` (reading the page's JSON) and `parse_copilot_csv` (reading the
fixture's CSV text) convert their respective input into the same list of
plain record dicts - `{"name", "team", "position", "gameweeks": [{"gw",
"minutes", "points"}, ...]}` - and hand it to `_predictions_from_records`,
so matching and `Prediction` building happen exactly once, the same way
regardless of where the data came from. Unlike the real "Download CSV"
button, this keeps minutes/points at full float precision (no
`Math.round`-style display rounding) so the `Prediction`s `fetch()` returns
match the page's underlying JSON values exactly, rather than a rounded
approximation of them.
"""

from __future__ import annotations

import csv
import io
import json
import re

import httpx

from fpl_solver.domain import Player, Prediction
from fpl_solver.sources.base import SourceError, fetch_text
from fpl_solver.sources.matching import ExternalRow, match_players

_GW_XPTS_RE = re.compile(r"^gw(\d+)_xpts$")

_VALID_POSITIONS = {"GK", "DEF", "MID", "FWD"}
_POSITION_ALIASES = {"GKP": "GK", "FW": "FWD"}

_UNMATCHED_THRESHOLD = 0.05

_FLIGHT_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', re.DOTALL)
_PLAYERS_MARKER = '"players":'


def _map_position(raw: str | None) -> str | None:
    if not raw:
        return None
    candidate = raw.strip().upper()
    candidate = _POSITION_ALIASES.get(candidate, candidate)
    return candidate if candidate in _VALID_POSITIONS else None


def _records_from_csv(text: str) -> list[dict]:
    """Turn CSV text in the `fpl_id,name,team,position,price,gw{N}_xmins,
    gw{N}_xpts,...` column scheme into the same plain record shape `fetch()`
    builds from the page's embedded JSON: `{"name", "team", "position",
    "gameweeks": [{"gw", "minutes", "points"}, ...]}`. A blank gw{N}_xpts
    cell means that gameweek just isn't in this row's window - it's left out
    of `gameweeks` entirely, not treated as malformed data."""
    reader = csv.DictReader(io.StringIO(text))
    fieldnames = reader.fieldnames or []
    gw_columns = sorted(int(m.group(1)) for name in fieldnames if (m := _GW_XPTS_RE.match(name)))

    records: list[dict] = []
    for row in reader:
        gameweeks = []
        for gw in gw_columns:
            xp_raw = row.get(f"gw{gw}_xpts")
            if xp_raw is None or xp_raw == "":
                continue
            mins_raw = row.get(f"gw{gw}_xmins")
            minutes = float(mins_raw) if mins_raw not in (None, "") else None
            gameweeks.append({"gw": gw, "minutes": minutes, "points": float(xp_raw)})

        records.append(
            {
                "name": row.get("name", ""),
                "team": row.get("team", ""),
                "position": row.get("position"),
                "gameweeks": gameweeks,
            }
        )

    return records


def _predictions_from_records(
    records: list[dict],
    players: dict[int, Player],
    aliases: dict[str, int],
) -> tuple[list[Prediction], list[ExternalRow]]:
    """Match each record to a player via Task 7's `match_players` (name +
    team), then emit one `Prediction` per (matched record, gameweek) pair.
    `play_prob` is derived from the gameweek's minutes: `min(minutes / 90,
    1.0)`, or `None` when minutes is `None`.

    Shared by `parse_copilot_csv` (CSV rows) and `FplCopilot.fetch()` (the
    page's embedded JSON) so matching and `Prediction` building happen
    exactly once, regardless of which format the records came from. A
    record missing a required field, or carrying a value of the wrong type,
    raises `KeyError`/`TypeError`/`ValueError`/`AttributeError` - `fetch()`
    wraps this call to turn those into `SourceError`.
    """
    rows = [
        ExternalRow(
            name=record["name"],
            team=record["team"],
            position=_map_position(record.get("position")),
        )
        for record in records
    ]

    matches, unmatched = match_players(rows, players, aliases)

    predictions: list[Prediction] = []
    for row_index, player_id in matches.items():
        for gw_entry in records[row_index]["gameweeks"]:
            gw = int(gw_entry["gw"])
            minutes = gw_entry["minutes"]
            points = gw_entry["points"]
            play_prob = min(minutes / 90, 1.0) if minutes is not None else None
            predictions.append(
                Prediction(
                    player_id=player_id,
                    gameweek=gw,
                    xp=float(points),
                    play_prob=play_prob,
                )
            )

    return predictions, unmatched


def parse_copilot_csv(
    text: str,
    players: dict[int, Player],
    aliases: dict[str, int],
) -> tuple[list[Prediction], list[ExternalRow]]:
    """Parse an FPL Copilot projections CSV into `Prediction`s.

    Matches each row to a player via Task 7's `match_players` (name + team),
    then emits one `Prediction` per (matched row, gameweek column) pair found
    in the header. `play_prob` is derived from the row's minutes column:
    `min(minutes / 90, 1.0)`.
    """
    records = _records_from_csv(text)
    return _predictions_from_records(records, players, aliases)


def _json_container_end(text: str, start: int) -> int:
    """Return the index just past the `[`/`{` opened at `start`, respecting
    quoted strings (so brackets/braces inside string values don't confuse the
    depth count)."""
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
            if depth == 0:
                return i + 1
    raise ValueError("unterminated JSON container in flight payload")


def _looks_like_seed_players(candidate: object) -> bool:
    """A real `seed.players` array is non-empty and every element is a dict
    with at least `name`, `team` and a `gameweeks` list — enough to rule out
    unrelated same-named `"players":[...]` arrays elsewhere in the page's
    flight payload (e.g. a nav/filter list) without over-fitting to every
    field we happen to use."""
    if not isinstance(candidate, list) or not candidate:
        return False
    return all(
        isinstance(p, dict) and "name" in p and "team" in p and isinstance(p.get("gameweeks"), list)
        for p in candidate
    )


def _extract_seed_players(html: str) -> list[dict]:
    """Pull the `seed.players` array out of the page's Next.js RSC flight
    payload (`self.__next_f.push([1, "..."])`). This is the same data the
    page's table (and its "Download CSV" button) renders from — it ships in
    the plain HTML response, no `/api/` call needed.

    Next.js can split a single flight payload across several `push` calls,
    so every chunk is decoded first and joined back in order before any
    searching happens — otherwise a `"players":[...]` array that straddles
    two chunks would never be found whole in either one.

    The joined payload can still contain more than one `"players":[...]`
    substring (e.g. a decoy list for some other widget), so every occurrence
    is checked — not just the first one found — and only a candidate that
    actually looks like player projection data is accepted."""
    chunks = []
    for match in _FLIGHT_PUSH_RE.finditer(html):
        try:
            chunks.append(json.loads('"' + match.group(1) + '"'))
        except json.JSONDecodeError:
            continue

    decoded = "".join(chunks)

    search_from = 0
    while True:
        idx = decoded.find(_PLAYERS_MARKER, search_from)
        if idx == -1:
            break
        search_from = idx + len(_PLAYERS_MARKER)

        array_start = search_from
        while array_start < len(decoded) and decoded[array_start] in " \t\n":
            array_start += 1
        if array_start >= len(decoded) or decoded[array_start] != "[":
            continue

        try:
            array_end = _json_container_end(decoded, array_start)
            candidate = json.loads(decoded[array_start:array_end])
        except (ValueError, json.JSONDecodeError):
            continue

        if _looks_like_seed_players(candidate):
            return candidate

    return []


class FplCopilot:
    id = "fpl_copilot"
    name = "FPL Copilot"
    url = "https://fplcopilot.com/expected-points"
    full = False  # anonymous access only exposes ~25 players

    def __init__(
        self,
        http: httpx.Client,
        players: dict[int, Player],
        aliases: dict[str, int],
    ) -> None:
        self._http = http
        self._players = players
        self._aliases = aliases

    def fetch(self, gameweeks: range) -> list[Prediction]:
        text = fetch_text(self._http, self.url)

        seed_players = _extract_seed_players(text)
        if not seed_players:
            raise SourceError(f"no player projections found on {self.url}")

        try:
            predictions, unmatched = _predictions_from_records(
                seed_players, self._players, self._aliases
            )
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise SourceError(f"malformed player data from {self.url}") from exc

        total_rows = len(seed_players)
        # A source this small drowning in a flat percentage (2 misses out of
        # 25 rows failing a 5% cutoff) would sink consensus over noise, so
        # the threshold is never less than 2 misses regardless of row count.
        threshold = max(2, total_rows * _UNMATCHED_THRESHOLD)
        if len(unmatched) > threshold:
            raise SourceError(
                f"too many unmatched rows from {self.url}: {len(unmatched)}/{total_rows}"
            )

        return [p for p in predictions if p.gameweek in gameweeks]
