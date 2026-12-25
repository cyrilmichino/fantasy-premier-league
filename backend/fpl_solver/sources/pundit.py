"""Fantasy Football Pundit expected-points source, as a `PredictionSource`.

Spike findings (25 Dec 2026)
----------------------------
`robots.txt` (https://www.fantasyfootballpundit.com/robots.txt) reads:

    User-Agent: *
    Allow: /
    Disallow: /admin
    Disallow: /api/
    Disallow: /search

`/fpl-points-predictor/` isn't covered by any `Disallow` line, so fetching it
(plain GET, `User-Agent: fpl-solver/0.1`, no login) is permitted; `/api/` is
disallowed and never called.

Like FPL Copilot, the page is a server-rendered Next.js app that ships its
whole table in the HTML response as an RSC "flight" payload
(`self.__next_f.push([1, "..."])`) - no separate JSON endpoint is needed, or
used, to read it. Unlike FPL Copilot, each row already carries FPL's own
player `code` rather than a name/team pair, so matching goes straight through
`code_to_id = {e["code"]: e["id"] for e in bootstrap["elements"]}` (fetched
once from the public `https://fantasy.premierleague.com/api/bootstrap-static/`
to build that map) instead of Task 7's name/team matcher.

The flight payload holds one record per (gameweek, player), found by scanning
for the literal `{"gw":` and slicing each object out with
`json_container_end` (a handful of unrelated `{"gw": {...}}` substrings exist
elsewhere in the payload - e.g. a deadline widget - so a candidate is only
kept once decoded if it also carries a `"player_code"` key). A captured
record looks like:

    {"gw": 17, "player_code": 223094, "web_name": "Haaland",
     "first_name": "Erling", "second_name": "Haaland",
     "position": "Forward", "element_type": 4, "team_name": "Man City",
     "team_short": "MCI", "team_abbr": "MCI", "badge_url": "/badges/43.webp",
     "price": "15.9", "selected_by_percent": "78.80",
     "predicted_points": "6.967", "predicted_points_start": "6.271",
     "start_pct": "90.00", "fixture_count": 1, "source": "odds",
     "opponent_abbr": "NEW", "is_home": false, "difficulty": 3}

Confirmed against the page's own table for several rows (Tarkowski, Welbeck,
Smith, Henderson, and Haaland across all 6 gameweeks seen):
`predicted_points_start == round(predicted_points * start_pct / 100, 3)` -
e.g. Haaland GW17 6.967 x 90.00% = 6.271. `predicted_points` is what the
player would score with certainty; `predicted_points_start` is that figure
already weighted down by the page's own estimate of their chance of
starting, so it - not `predicted_points` - is `xp` here, exactly as FPL
Copilot's weighted figure is used instead of a separate play-probability
discount. `start_pct` ("90.00") becomes `play_prob` via `/ 100`.

That day the payload held 2094 records: 349 distinct players (all 349 codes
matched the same day's bootstrap-static) across gw range 17-22, with every
row's `fixture_count == 1` and no duplicate (player_code, gw) pair - i.e. no
blank/double gameweek present in this capture. `parse_pundit_records` still
sums `xp` and takes the max `play_prob` for any duplicate (player, gw) pair
it does see, per the brief, since a double gameweek is only a matter of time
(the page already carries a `fixture_count` field for exactly this case)
even though none of the 30 rows saved to the fixture needed it for real.
"""

from __future__ import annotations

import json

import httpx

from fpl_solver.domain import Prediction
from fpl_solver.sources.base import SourceError, check_unmatched, fetch_text
from fpl_solver.sources.nextjs import flight_text, json_container_end

_RECORD_MARKER = '{"gw":'


def _extract_records(html: str) -> list[dict]:
    """Pull every per-(gameweek, player) record out of the page's Next.js RSC
    flight payload. Every `{"gw":` occurrence is checked (not just the
    first), since the payload holds other, unrelated `{"gw": ...}` objects
    (e.g. a deadline widget) - only a decoded candidate that also carries a
    `"player_code"` key is a real prediction row."""
    decoded = flight_text(html)

    records = []
    search_from = 0
    while True:
        idx = decoded.find(_RECORD_MARKER, search_from)
        if idx == -1:
            break
        search_from = idx + len(_RECORD_MARKER)

        try:
            end = json_container_end(decoded, idx)
            candidate = json.loads(decoded[idx:end])
        except (ValueError, json.JSONDecodeError):
            continue

        if isinstance(candidate, dict) and "player_code" in candidate:
            records.append(candidate)

    return records


def parse_pundit_records(
    records: list[dict], code_to_id: dict[int, int]
) -> tuple[list[Prediction], int]:
    """Turn raw Pundit records into `Prediction`s, keyed by FPL player code.

    `xp` is `predicted_points_start` (already weighted by `start_pct`);
    `play_prob` is `start_pct / 100`. A row whose `player_code` isn't in
    `code_to_id` is dropped and counted as unmatched rather than raising -
    callers decide how many unmatched rows is too many. Exact duplicate
    records (identical content - e.g. the flight payload accidentally
    repeating a `push` chunk) are collapsed to one before combining, so they
    don't inflate `xp`; two *distinct* rows for the same (player, gameweek)
    - a genuine double gameweek - are still combined: `xp` summed, `play_prob`
    the max of the two. A malformed record (missing/wrong-typed field) raises
    `KeyError`/`TypeError`/`ValueError`, left to the caller to turn into a
    `SourceError`.
    """
    seen: set[str] = set()
    deduped: list[dict] = []
    for record in records:
        fingerprint = json.dumps(record, sort_keys=True)
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        deduped.append(record)

    by_key: dict[tuple[int, int], Prediction] = {}
    unmatched = 0

    for record in deduped:
        gw = int(record["gw"])
        player_code = int(record["player_code"])
        xp = float(record["predicted_points_start"])
        play_prob = float(record["start_pct"]) / 100

        player_id = code_to_id.get(player_code)
        if player_id is None:
            unmatched += 1
            continue

        key = (player_id, gw)
        existing = by_key.get(key)
        if existing is None:
            by_key[key] = Prediction(player_id=player_id, gameweek=gw, xp=xp, play_prob=play_prob)
        else:
            by_key[key] = Prediction(
                player_id=player_id,
                gameweek=gw,
                xp=existing.xp + xp,
                play_prob=max(existing.play_prob, play_prob),
            )

    return list(by_key.values()), unmatched


class Pundit:
    id = "pundit"
    name = "Fantasy Football Pundit"
    url = "https://www.fantasyfootballpundit.com/fpl-points-predictor/"
    full = True

    def __init__(self, http: httpx.Client, bootstrap: dict) -> None:
        self._http = http
        self._code_to_id = {e["code"]: e["id"] for e in bootstrap["elements"]}

    def fetch(self, gameweeks: range) -> list[Prediction]:
        text = fetch_text(self._http, self.url)

        records = _extract_records(text)
        if not records:
            raise SourceError(f"no records found on {self.url}")

        try:
            predictions, unmatched = parse_pundit_records(records, self._code_to_id)
        except (KeyError, TypeError, ValueError) as exc:
            raise SourceError(f"malformed record from {self.url}") from exc

        total_rows = len(records)
        check_unmatched(unmatched, total_rows, self.url)

        return [p for p in predictions if p.gameweek in gameweeks]
