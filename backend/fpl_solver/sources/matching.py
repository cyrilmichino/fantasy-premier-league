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

# Latin letters NFKD doesn't decompose into a base letter + combining accent
# (they're distinct code points, not accented variants), so they'd otherwise
# vanish entirely once combining marks are stripped out.
_TRANSLITERATION_TABLE = str.maketrans(
    {
        "ø": "o",
        "Ø": "o",
        "æ": "ae",
        "Æ": "ae",
        "œ": "oe",
        "Œ": "oe",
        "ß": "ss",
        "þ": "th",
        "Þ": "th",
        "ð": "d",
        "Ð": "d",
        "ł": "l",
        "Ł": "l",
        "đ": "d",
        "Đ": "d",
    }
)


@dataclass(frozen=True)
class ExternalRow:
    name: str
    team: str
    position: Position | None = None


def normalise(s: str) -> str:
    """Transliterate non-decomposing Latin letters, NFKD-normalise, strip accents,
    lowercase, and collapse separators to single spaces."""
    transliterated = s.translate(_TRANSLITERATION_TABLE)
    decomposed = unicodedata.normalize("NFKD", transliterated)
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

        name = normalise(row.name)
        if not name:
            unmatched.append(row)
            continue

        candidates = [
            player
            for player in players.values()
            if player.team_id == team_id
            and player.id not in claimed
            and (row.position is None or player.position == row.position)
        ]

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
    """Containment on whole words: the row's tokens are a subset of the
    candidate's full-name tokens, or vice versa. Plain substring containment
    would let a short name like "Kim" match inside an unrelated "Joakim"."""
    name_tokens = set(name.split())
    if not name_tokens:
        return None

    hits = []
    for player in candidates:
        full_tokens = set(normalise(player.full_name).split())
        if full_tokens and (name_tokens <= full_tokens or full_tokens <= name_tokens):
            hits.append(player)
    return hits[0] if len(hits) == 1 else None


def _unique_close_match(candidates: list[Player], name: str) -> Player | None:
    groups: dict[str, list[Player]] = {}
    for player in candidates:
        groups.setdefault(normalise(player.full_name), []).append(player)

    hits = get_close_matches(name, groups.keys(), n=2, cutoff=0.85)
    if len(hits) != 1:
        return None

    group = groups[hits[0]]
    return group[0] if len(group) == 1 else None
