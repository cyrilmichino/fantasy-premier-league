"""FPL's own `ep_next` expected-points figure, exposed as a `PredictionSource`.

`ep_next` only ever covers the upcoming gameweek (FPL doesn't publish a
multi-gameweek forecast), so this source has nothing to say about any other
gameweek in the requested range.
"""

from fpl_solver.domain import Prediction

_POSITION_TYPES = {1, 2, 3, 4}


class FplOfficial:
    id = "fpl_official"
    name = "FPL official"
    url = "https://fantasy.premierleague.com"

    def __init__(self, bootstrap: dict, next_gw: int) -> None:
        self._bootstrap = bootstrap
        self._next_gw = next_gw

    def fetch(self, gameweeks: range) -> list[Prediction]:
        if self._next_gw not in gameweeks:
            return []

        preds = []
        for element in self._bootstrap["elements"]:
            if element["element_type"] not in _POSITION_TYPES:
                continue
            ep_next = element["ep_next"]
            xp = float(ep_next) if ep_next is not None else 0.0
            preds.append(
                Prediction(
                    player_id=element["id"],
                    gameweek=self._next_gw,
                    xp=xp,
                    play_prob=None,
                )
            )
        return preds
