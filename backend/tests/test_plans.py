import pytest

import fpl_solver.optimiser.plans as plans_module
from fpl_solver import rules
from fpl_solver.optimiser.plans import plan_options
from fpl_solver.optimiser.types import InfeasibleError, Settings, SolverTimeout
from tests.factories import flat_predictions, make_player, make_pool, make_squad

GWS = range(10, 15)


def _squad_ids(pool):
    """A legal 15: GKs from clubs 1-2, DEF/MID from 1-5, FWDs from 3-5 (3 per club)."""
    wanted = {"GK": (1, 2), "DEF": (1, 2, 3, 4, 5), "MID": (1, 2, 3, 4, 5), "FWD": (3, 4, 5)}
    return [
        next(p.id for p in pool.values() if p.position == pos and p.team_id == team)
        for pos, teams in wanted.items()
        for team in teams
    ]


def _premium(pool, xp=2.1):
    """Owned players a touch above the flat 2.0 market, so zero-gain swaps never tie the roll."""
    return {(pid, gw): xp for pid in _squad_ids(pool) for gw in GWS}


def _setup(*extra, overrides=None, **squad_kw):
    pool = make_pool()
    pool.update({p.id: p for p in extra})
    squad = make_squad(pool, _squad_ids(pool), **squad_kw)
    preds = flat_predictions(pool, GWS, overrides={**_premium(pool), **(overrides or {})})
    return squad, pool, preds


def test_recommends_roll_when_gain_below_threshold():
    star = make_player(999, "MID", team_id=20, price=50)
    squad, pool, preds = _setup(star, overrides={(999, gw): 2.2 for gw in GWS})
    result = plan_options(squad, pool, preds, Settings())
    assert result.plans
    assert 0 < result.plans[0].gain < Settings().min_gain
    assert result.recommend_roll is True


def test_recommends_plan_when_gain_clears_threshold():
    star = make_player(999, "MID", team_id=20, price=50)
    squad, pool, preds = _setup(star, overrides={(999, gw): 5.1 for gw in GWS})
    result = plan_options(squad, pool, preds, Settings())
    assert result.recommend_roll is False
    assert result.plans[0].gain > 1.0


def test_plans_are_distinct_and_sorted():
    stars = [make_player(996 + i, "MID", team_id=16 + i, price=50) for i in range(3)]
    overrides = {(star.id, gw): 3.0 + i for i, star in enumerate(stars) for gw in GWS}
    squad, pool, preds = _setup(*stars, overrides=overrides)
    result = plan_options(squad, pool, preds, Settings())

    assert len(result.plans) >= 3
    squads = [(squad.ids - set(p.transfers_out)) | set(p.transfers_in) for p in result.plans]
    assert len(set(squads)) == len(squads)
    net_xps = [p.net_xp for p in result.plans]
    assert net_xps == sorted(net_xps, reverse=True)


def test_wildcard_roll_is_no_chip(monkeypatch):
    squad, pool, preds = _setup()
    settings = Settings(chip="wildcard")
    real_solve = plans_module.solve
    seen_roll_settings = []

    def spy(squad_, players_, predictions_, settings_, **kwargs):
        if kwargs.get("force_roll"):
            seen_roll_settings.append(settings_)
        return real_solve(squad_, players_, predictions_, settings_, **kwargs)

    monkeypatch.setattr(plans_module, "solve", spy)
    result = plan_options(squad, pool, preds, settings)

    assert result.roll.transfers_in == ()
    assert seen_roll_settings[0].chip is None


def test_free_hit_roll_has_single_gameweek_xp():
    squad, pool, preds = _setup()
    settings = Settings(chip="freehit", horizon=5)
    result = plan_options(squad, pool, preds, settings)
    assert list(result.roll.xp_by_gw) == [squad.next_gw]


def test_wildcard_alternatives_are_distinct_squads():
    squad, pool, preds = _setup()
    settings = Settings(chip="wildcard")
    result = plan_options(squad, pool, preds, settings)

    assert len(result.plans) >= 2
    squads = [
        frozenset((squad.ids - set(p.transfers_out)) | set(p.transfers_in))
        for p in result.plans
    ]
    assert len(squads) == len(set(squads))


def test_unavailable_wildcard_raises_not_swallowed():
    squad, pool, preds = _setup(chips=rules.CHIPS - {"wildcard"})
    with pytest.raises(InfeasibleError, match="Wildcard already used"):
        plan_options(squad, pool, preds, Settings(chip="wildcard"))


def test_unavailable_free_hit_raises_not_swallowed():
    squad, pool, preds = _setup(chips=rules.CHIPS - {"freehit"})
    with pytest.raises(InfeasibleError, match="Free Hit already used"):
        plan_options(squad, pool, preds, Settings(chip="freehit"))


def test_bad_horizon_under_free_hit_raises_not_swallowed():
    squad, pool, preds = _setup()
    with pytest.raises(InfeasibleError, match="horizon"):
        plan_options(squad, pool, preds, Settings(chip="freehit", horizon=0))


def test_same_in_different_out_both_listed():
    # Swapping any owned MID for the star gains the same, so several plans share the IN.
    star = make_player(999, "MID", team_id=20, price=50)
    squad, pool, preds = _setup(star, overrides={(999, gw): 5.0 for gw in GWS})
    result = plan_options(squad, pool, preds, Settings())
    outs = {p.transfers_out for p in result.plans if p.transfers_in == (999,)}
    assert len(outs) >= 2


def _timeout_after(monkeypatch, n_alternatives):
    """Real roll and first n alternatives, then a solver time-limit stop."""
    real_solve = plans_module.solve
    calls = []

    def fake(*args, **kwargs):
        if not kwargs.get("force_roll"):
            calls.append(1)
            if len(calls) > n_alternatives:
                raise SolverTimeout("solver stopped before proving the best plan")
        return real_solve(*args, **kwargs)

    monkeypatch.setattr(plans_module, "solve", fake)


def test_timeout_after_some_plans_keeps_them(monkeypatch):
    star = make_player(999, "MID", team_id=20, price=50)
    squad, pool, preds = _setup(star, overrides={(999, gw): 5.1 for gw in GWS})
    _timeout_after(monkeypatch, 1)
    result = plan_options(squad, pool, preds, Settings())
    assert len(result.plans) == 1
    assert result.recommend_roll is False


def test_timeout_before_any_plan_raises(monkeypatch):
    squad, pool, preds = _setup()
    _timeout_after(monkeypatch, 0)
    with pytest.raises(SolverTimeout):
        plan_options(squad, pool, preds, Settings())
