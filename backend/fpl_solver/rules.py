"""FPL rule constants shared across the solver.

Values from docs/plans/2026-12-24-phase-1-engine.md, "Global Constraints".
"""

SQUAD_QUOTA: dict[str, int] = {"GK": 2, "DEF": 5, "MID": 5, "FWD": 3}

XI_MIN: dict[str, int] = {"GK": 1, "DEF": 3, "MID": 2, "FWD": 1}
XI_MAX: dict[str, int] = {"GK": 1, "DEF": 5, "MID": 5, "FWD": 3}

CLUB_LIMIT = 3
MAX_FREE_TRANSFERS = 5
HIT_COST = 4
CAPTAIN_MULTIPLIER = 2
TRIPLE_CAPTAIN_MULTIPLIER = 3
SECOND_HALF_START = 20
LAST_GAMEWEEK = 38

CHIPS: frozenset[str] = frozenset({"wildcard", "freehit", "bboost", "3xc"})
