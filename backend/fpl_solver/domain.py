"""Core domain types shared across the solver.

All types are immutable (`@dataclass(frozen=True)`) value objects: they carry
data, not behaviour, so sources, the optimiser and tests can all pass the same
shapes around without worrying about mutation.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

Position = Literal["GK", "DEF", "MID", "FWD"]
Chip = Literal["wildcard", "freehit", "bboost", "3xc"]


@dataclass(frozen=True)
class Player:
    id: int
    web_name: str
    full_name: str
    team_id: int
    team_short: str
    position: Position
    price: int
    status: str
    chance_next: float  # 0-1, never None


@dataclass(frozen=True)
class Gameweek:
    id: int
    deadline: datetime
    finished: bool
    is_current: bool
    is_next: bool


@dataclass(frozen=True)
class OwnedPlayer:
    player_id: int
    purchase_price: int
    selling_price: int


@dataclass(frozen=True)
class SquadState:
    team_id: int
    next_gw: int
    players: tuple[OwnedPlayer, ...]
    bank: int
    free_transfers: int
    chips_available: frozenset[str]

    @property
    def ids(self) -> frozenset[int]:
        return frozenset(p.player_id for p in self.players)


@dataclass(frozen=True)
class Prediction:
    player_id: int
    gameweek: int
    xp: float  # already probability-weighted
    play_prob: float | None
