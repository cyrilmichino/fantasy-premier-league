"""FPL's own `ep_next` expected-points figure, exposed as a `PredictionSource`.

`ep_next` only ever covers the upcoming gameweek (FPL doesn't publish a
multi-gameweek forecast), so this source has nothing to say about any other
gameweek in the requested range.
"""

from fpl_solver.domain import Prediction
from fpl_solver.fpl_api import POSITION_NAMES


class FplOfficial:
    id = "fpl_official"
    name = "FPL official"
    url = "https://fantasy.premierleague.com"
    full = True

    def __init__(self, bootstrap: dict, next_gw: int) -> None:
        self._bootstrap = bootstrap
        self._next_gw = next_gw

    def fetch(self, gameweeks: range) -> list[Prediction]:
        if self._next_gw not in gameweeks:
            return []

        preds = []
        for element in self._bootstrap["elements"]:
            if element["element_type"] not in POSITION_NAMES:
                continue
            ep_next = element["ep_next"]
            if ep_next is None:
                # No figure published for this player (e.g. long-term
                # injury) - skip rather than claim a confident 0.0, which
                # would be indistinguishable from "definitely nil points".
                continue
            preds.append(
                Prediction(
                    player_id=element["id"],
                    gameweek=self._next_gw,
                    xp=float(ep_next),
                    play_prob=None,
                )
            )
        return preds
