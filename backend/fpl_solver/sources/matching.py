"""Match third-party prediction rows (player name + team name) to FPL ids.

Prediction sites give human-readable names, not FPL element ids, so this
module resolves an `ExternalRow` to a `Player` by team, then by name, using
three increasingly loose tiers. A row only advances to the next tier when
the current one can't find a *unique* candidate — ambiguity is treated the
same as no match, since guessing wrong silently corrupts predictions.
"""

import re
import unicodedata
from dataclasses import dataclass
from difflib import get_close_matches

from fpl_solver.domain import Player, Position

_NON_ALPHANUMERIC = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class ExternalRow:
    name: str
    team: str
    position: Position | None = None


def normalise(s: str) -> str:
    """NFKD-normalise, strip accents, lowercase, collapse separators to single spaces."""
    decomposed = unicodedata.normalize("NFKD", s)
    without_accents = "".join(c for c in decomposed if not unicodedata.combining(c))
    return _NON_ALPHANUMERIC.sub(" ", without_accents.lower()).strip()


def team_aliases(bootstrap: dict) -> dict[str, int]:
    """Map normalised team name and short name to the FPL team id."""
    aliases: dict[str, int] = {}
    for team in bootstrap["teams"]:
        aliases[normalise(team["name"])] = team["id"]
        aliases[normalise(team["short_name"])] = team["id"]
    return aliases


def match_players(
    rows: list[ExternalRow],
    players: dict[int, Player],
    team_aliases: dict[str, int],
) -> tuple[dict[int, int], list[ExternalRow]]:
    """Resolve each row to a player id, in input order.

    Returns the row index -> player id map, plus the rows that couldn't be
    matched (unknown team, or no unique candidate at any tier).
    """
    matches: dict[int, int] = {}
    unmatched: list[ExternalRow] = []
    claimed: set[int] = set()

    for index, row in enumerate(rows):
        team_id = team_aliases.get(normalise(row.team))
        if team_id is None:
            unmatched.append(row)
            continue

        candidates = [
            player
            for player in players.values()
            if player.team_id == team_id
            and player.id not in claimed
            and (row.position is None or player.position == row.position)
        ]

        name = normalise(row.name)
        player = (
            _unique_exact_match(candidates, name)
            or _unique_containment_match(candidates, name)
            or _unique_close_match(candidates, name)
        )

        if player is None:
            unmatched.append(row)
            continue

        matches[index] = player.id
        claimed.add(player.id)

    return matches, unmatched


def _unique_exact_match(candidates: list[Player], name: str) -> Player | None:
    hits = [
        player
        for player in candidates
        if normalise(player.web_name) == name or normalise(player.full_name) == name
    ]
    return hits[0] if len(hits) == 1 else None


def _unique_containment_match(candidates: list[Player], name: str) -> Player | None:
    hits = []
    for player in candidates:
        full_name = normalise(player.full_name)
        if name in full_name or full_name in name:
            hits.append(player)
    return hits[0] if len(hits) == 1 else None


def _unique_close_match(candidates: list[Player], name: str) -> Player | None:
    by_full_name = {normalise(player.full_name): player for player in candidates}
    hits = get_close_matches(name, by_full_name.keys(), n=2, cutoff=0.85)
    return by_full_name[hits[0]] if len(hits) == 1 else None
