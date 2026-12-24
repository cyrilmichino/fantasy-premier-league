"""Combine predictions from multiple sources into one list, averaging over
whichever sources actually cover a given (player, gameweek) pair."""

from collections.abc import Mapping

from fpl_solver.domain import Prediction


def consensus(by_source: Mapping[str, list[Prediction]]) -> list[Prediction]:
    grouped: dict[tuple[int, int], list[Prediction]] = {}
    for preds in by_source.values():
        for pred in preds:
            key = (pred.player_id, pred.gameweek)
            grouped.setdefault(key, []).append(pred)

    out = []
    for (player_id, gameweek), preds in grouped.items():
        xp = sum(p.xp for p in preds) / len(preds)
        play_probs = [p.play_prob for p in preds if p.play_prob is not None]
        play_prob = sum(play_probs) / len(play_probs) if play_probs else None
        out.append(Prediction(player_id=player_id, gameweek=gameweek, xp=xp, play_prob=play_prob))
    return out
