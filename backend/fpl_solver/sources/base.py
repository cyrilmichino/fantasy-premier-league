"""Shared contract for expected-points prediction sources.

A `PredictionSource` is anything that can produce `Prediction`s for a range
of gameweeks: the FPL official `ep_next` figure, a third-party model, etc.
Sources are kept interchangeable so the engine can combine them (see
`consensus.py`) without caring where a given prediction came from.
"""

from typing import Protocol

from fpl_solver.domain import Prediction


class PredictionSource(Protocol):
    id: str
    name: str
    url: str

    def fetch(self, gameweeks: range) -> list[Prediction]: ...


class SourceError(Exception):
    """Raised when a source fails to produce predictions."""


def coverage(preds: list[Prediction]) -> set[int]:
    return {p.gameweek for p in preds}
