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

`FplCopilot.fetch()` reflects this: it `GET`s the public page (`self.url`),
extracts the same embedded JSON a browser already has, reconstructs CSV text
in the same column shape the site's own button would produce, and hands that
to `parse_copilot_csv` — so the parser is exercised the same way whether its
input came from the page or from the captured fixture. Unlike the real
button, the reconstructed CSV keeps minutes/points at full float precision
(no `Math.round`-style display rounding) so the `Prediction`s `fetch()`
returns match the page's underlying JSON values exactly, rather than a
rounded approximation of them.
"""

from __future__ import annotations

import csv
import io
import json
import re

import httpx

from fpl_solver.domain import Player, Prediction
from fpl_solver.sources.base import SourceError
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
    reader = csv.DictReader(io.StringIO(text))
    fieldnames = reader.fieldnames or []
    gameweeks = sorted(int(m.group(1)) for name in fieldnames if (m := _GW_XPTS_RE.match(name)))

    rows: list[ExternalRow] = []
    records: list[dict[str, str]] = []
    for record in reader:
        rows.append(
            ExternalRow(
                name=record.get("name", ""),
                team=record.get("team", ""),
                position=_map_position(record.get("position")),
            )
        )
        records.append(record)

    matches, unmatched = match_players(rows, players, aliases)

    predictions: list[Prediction] = []
    for row_index, player_id in matches.items():
        record = records[row_index]
        for gw in gameweeks:
            xp_raw = record.get(f"gw{gw}_xpts")
            if xp_raw is None or xp_raw == "":
                continue
            mins_raw = record.get(f"gw{gw}_xmins")
            play_prob = min(float(mins_raw) / 90, 1.0) if mins_raw else None
            predictions.append(
                Prediction(
                    player_id=player_id,
                    gameweek=gw,
                    xp=float(xp_raw),
                    play_prob=play_prob,
                )
            )

    return predictions, unmatched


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

    A flight payload can contain more than one `"players":[...]` substring
    (e.g. a decoy list for some other widget), so every occurrence in every
    chunk is checked — not just the first one found — and only a candidate
    that actually looks like player projection data is accepted."""
    for match in _FLIGHT_PUSH_RE.finditer(html):
        try:
            decoded = json.loads('"' + match.group(1) + '"')
        except json.JSONDecodeError:
            continue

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


def _csv_quote(value: str) -> str:
    if re.search(r'[",\n]', value):
        return '"' + value.replace('"', '""') + '"'
    return value


def _csv_text_from_players(players: list[dict]) -> str:
    """Reconstruct the exact CSV text FPL Copilot's own "Download CSV"
    button would produce for this player data (see module docstring for the
    reverse-engineered column scheme)."""
    gameweeks = sorted({gw["gw"] for player in players for gw in player.get("gameweeks", [])})

    header = ["fpl_id", "name", "team", "position", "price"]
    for gw in gameweeks:
        header += [f"gw{gw}_xmins", f"gw{gw}_xpts"]

    lines = [",".join(header)]
    for player in players:
        by_gw = {gw["gw"]: gw for gw in player.get("gameweeks", [])}
        row = [
            str(player.get("id", "")),
            _csv_quote(str(player.get("name", ""))),
            str(player.get("team", "")),
            str(player.get("position", "")),
            str(player.get("price", "")),
        ]
        for gw in gameweeks:
            data = by_gw.get(gw)
            if data is None:
                row += ["", ""]
            else:
                # No rounding here: write the raw floats so the Predictions
                # fetch() returns equal the page's JSON values exactly, not
                # a display-rounded approximation of them.
                row += [str(data["minutes"]), str(data["points"])]
        lines.append(",".join(row))

    return "\n".join(lines) + "\n"


class FplCopilot:
    id = "fpl_copilot"
    name = "FPL Copilot"
    url = "https://fplcopilot.com/expected-points"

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
        try:
            response = self._http.get(self.url)
        except httpx.TimeoutException as exc:
            raise SourceError(f"timed out fetching {self.url}") from exc
        except httpx.TransportError as exc:
            raise SourceError(f"transport error fetching {self.url}") from exc

        if response.status_code >= 400:
            raise SourceError(f"{response.status_code} fetching {self.url}")

        seed_players = _extract_seed_players(response.text)
        if not seed_players:
            raise SourceError(f"no player projections found on {self.url}")

        csv_text = _csv_text_from_players(seed_players)
        predictions, unmatched = parse_copilot_csv(csv_text, self._players, self._aliases)

        total_rows = len(seed_players)
        if total_rows and len(unmatched) / total_rows > _UNMATCHED_THRESHOLD:
            raise SourceError(
                f"too many unmatched rows from {self.url}: {len(unmatched)}/{total_rows}"
            )

        return [p for p in predictions if p.gameweek in gameweeks]
