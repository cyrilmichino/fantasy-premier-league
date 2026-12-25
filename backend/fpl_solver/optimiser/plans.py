"""Plan options: the roll baseline, up to `settings.plans` distinct alternatives,
and whether rolling is recommended over the best alternative."""

from dataclasses import dataclass, replace

from fpl_solver.domain import Player, Prediction, SquadState
from fpl_solver.optimiser.model import solve, validate
from fpl_solver.optimiser.types import InfeasibleError, Plan, Settings


@dataclass(frozen=True)
class PlanSet:
    roll: Plan
    plans: tuple[Plan, ...]
    recommend_roll: bool


def _roll_settings(settings: Settings) -> Settings:
    """Wildcard and Free Hit roll by saving the chip; Free Hit also values a
    single gameweek, same as the plan itself under that chip."""
    if settings.chip == "freehit":
        return replace(settings, chip=None, horizon=1)
    if settings.chip == "wildcard":
        return replace(settings, chip=None)
    return settings


def plan_options(
    squad: SquadState,
    players: dict[int, Player],
    predictions: list[Prediction],
    settings: Settings,
) -> PlanSet:
    # Validate the caller's real settings before the roll: `_roll_settings` swaps the
    # chip to None (and Free Hit's horizon to 1), which would otherwise mask a bad
    # chip/horizon as a merely-exhausted search once the alternatives loop hits it.
    validate(squad, settings)
    roll = solve(squad, players, predictions, _roll_settings(settings), force_roll=True)

    unlimited = settings.chip in ("wildcard", "freehit")
    exclude = [squad.ids if unlimited else frozenset()]
    plans = []
    for _ in range(settings.plans):
        try:
            p = solve(squad, players, predictions, settings, exclude=exclude)
        except InfeasibleError:
            break
        if unlimited:
            cut = (squad.ids - set(p.transfers_out)) | set(p.transfers_in)
        else:
            cut = frozenset(p.transfers_in)
        exclude.append(cut)
        plans.append(replace(p, gain=p.net_xp - roll.net_xp))

    recommend_roll = not plans or plans[0].gain < settings.min_gain
    return PlanSet(roll=roll, plans=tuple(plans), recommend_roll=recommend_roll)
