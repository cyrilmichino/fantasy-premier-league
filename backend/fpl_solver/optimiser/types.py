"""Inputs and outputs of the optimiser."""

from dataclasses import dataclass

from fpl_solver.domain import Chip


@dataclass(frozen=True)
class Settings:
    horizon: int = 5
    decay: float = 0.9
    chip: Chip | None = None
    allow_hits: bool = False
    max_hits: int = 1
    min_gain: float = 1.0
    min_play_prob: float = 0.75
    locked: frozenset[int] = frozenset()
    banned: frozenset[int] = frozenset()
    plans: int = 5


@dataclass(frozen=True)
class Plan:
    transfers_out: tuple[int, ...]
    transfers_in: tuple[int, ...]
    hits: int
    bank_after: int
    xp_by_gw: dict[int, float]  # undecayed lineup + captain points, before hits
    net_xp: float  # sum of decay^(g-g0) * xp_by_gw[g], minus HIT_COST * hits
    starting_xi: tuple[int, ...]
    bench: tuple[int, ...]  # GK first, then outfielders in auto-sub order
    captain: int
    vice: int
    gain: float = 0.0


class InfeasibleError(ValueError):
    """The request can't be solved: bad settings, missing data or no feasible squad."""


class SolverTimeout(InfeasibleError):
    """The solver hit its time limit before proving a plan optimal."""
