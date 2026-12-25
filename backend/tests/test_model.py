import pulp
import pytest

from fpl_solver.optimiser.model import solve
from fpl_solver.optimiser.types import InfeasibleError, Settings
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


def _setup(*extra, per_team=(2, 5, 5, 3), overrides=None, **squad_kw):
    pool = make_pool(per_team=per_team)
    pool.update({p.id: p for p in extra})
    squad = make_squad(pool, _squad_ids(pool), **squad_kw)
    preds = flat_predictions(pool, GWS, overrides=overrides or {})
    return squad, pool, preds


def _boost(pid, xp, gws=GWS):
    return {(pid, gw): xp for gw in gws}


def test_no_upgrade_matches_roll():
    squad, pool, preds = _setup()
    plan = solve(squad, pool, preds, Settings())
    roll = solve(squad, pool, preds, Settings(), force_roll=True)
    assert roll.transfers_in == () and roll.transfers_out == ()
    assert plan.net_xp == pytest.approx(roll.net_xp)


def test_single_upgrade_taken():
    star = make_player(999, "MID", team_id=20, price=50)
    squad, pool, preds = _setup(star, overrides=_boost(999, 5.0))
    plan = solve(squad, pool, preds, Settings())
    assert plan.transfers_in == (999,) and plan.hits == 0
    assert len(plan.transfers_out) == 1
    assert pool[plan.transfers_out[0]].position == "MID"
    assert plan.bank_after == 0
    assert plan.captain == 999


def test_unaffordable_upgrade_skipped():
    star = make_player(999, "MID", team_id=20, price=80)
    cheaper = make_player(998, "MID", team_id=19, price=50)
    squad, pool, preds = _setup(star, cheaper, overrides=_boost(999, 5.0) | _boost(998, 4.0))
    plan = solve(squad, pool, preds, Settings())
    assert plan.transfers_in == (998,)


def test_club_limit_respected():
    # Squad already holds 3 from club 1 (GK, DEF, MID); a club-1 FWD would make 4.
    blocked = make_player(999, "FWD", team_id=1, price=50)
    allowed = make_player(998, "FWD", team_id=6, price=50)
    squad, pool, preds = _setup(blocked, allowed, overrides=_boost(999, 5.0) | _boost(998, 4.0))
    assert sum(pool[pid].team_id == 1 for pid in squad.ids) == 3
    plan = solve(squad, pool, preds, Settings())
    assert plan.transfers_in == (998,)


def test_hits_only_when_allowed():
    a = make_player(998, "MID", team_id=19, price=50)
    b = make_player(999, "MID", team_id=20, price=50)
    squad, pool, preds = _setup(a, b, overrides=_boost(998, 5.0) | _boost(999, 5.0))

    no_hits = solve(squad, pool, preds, Settings())
    assert len(no_hits.transfers_in) == 1 and set(no_hits.transfers_in) <= {998, 999}
    assert no_hits.hits == 0

    hits = solve(squad, pool, preds, Settings(allow_hits=True, max_hits=1))
    assert hits.transfers_in == (998, 999) and hits.hits == 1
    weighted = sum(0.9 ** (gw - 10) * xp for gw, xp in hits.xp_by_gw.items())
    assert hits.net_xp == pytest.approx(weighted - 4)


def test_decay_changes_choice():
    a = make_player(998, "MID", team_id=19, price=50)  # +6 at GW10 only
    b = make_player(999, "MID", team_id=20, price=50)  # +8 at GW14 only
    squad, pool, preds = _setup(a, b, overrides={(998, 10): 8.0, (999, 14): 10.0})
    assert solve(squad, pool, preds, Settings(decay=0.5)).transfers_in == (998,)
    assert solve(squad, pool, preds, Settings(decay=1.0)).transfers_in == (999,)


def test_formation_captain_and_bench():
    pool = make_pool()
    ids = _squad_ids(pool)
    squad = make_squad(pool, ids)
    # Distinct squad xp (rising with id order), market far below the squad.
    squad_xp = {pid: 1.0 + 0.4 * i for i, pid in enumerate(ids)}
    overrides = {(pid, gw): xp for pid, xp in squad_xp.items() for gw in GWS}
    preds = flat_predictions(pool, GWS, xp=0.5, overrides=overrides)

    plan = solve(squad, pool, preds, Settings())

    assert plan.transfers_in == ()
    assert len(plan.starting_xi) == 11 and len(plan.bench) == 4
    assert set(plan.starting_xi) | set(plan.bench) == squad.ids
    counts = {
        pos: sum(pool[p].position == pos for p in plan.starting_xi)
        for pos in ("GK", "DEF", "MID", "FWD")
    }
    assert counts["GK"] == 1 and counts["DEF"] >= 3 and counts["MID"] >= 2 and counts["FWD"] >= 1

    starters_by_xp = sorted(plan.starting_xi, key=lambda p: -squad_xp[p])
    assert plan.captain == starters_by_xp[0]
    assert plan.vice == starters_by_xp[1]

    assert pool[plan.bench[0]].position == "GK"
    bench_xp = [squad_xp[p] for p in plan.bench[1:]]
    assert bench_xp == sorted(bench_xp, reverse=True)


def test_horizon_beyond_coverage_raises():
    pool = make_pool()
    squad = make_squad(pool, _squad_ids(pool))
    preds = flat_predictions(pool, [10])
    with pytest.raises(InfeasibleError, match="covers GW10 only"):
        solve(squad, pool, preds, Settings(horizon=5))


def test_partial_gameweek_counts_as_uncovered():
    pool = make_pool()
    squad = make_squad(pool, _squad_ids(pool))
    preds = flat_predictions(pool, [10]) + flat_predictions(list(pool)[:5], [11])
    with pytest.raises(InfeasibleError, match="covers GW10 only"):
        solve(squad, pool, preds, Settings(horizon=2))


def test_no_coverage_at_all_raises():
    pool = make_pool()
    squad = make_squad(pool, _squad_ids(pool))
    with pytest.raises(InfeasibleError, match="no gameweek in the horizon"):
        solve(squad, pool, flat_predictions(pool, [20]), Settings(horizon=2))


def test_locked_not_owned_raises():
    squad, pool, preds = _setup()
    not_owned = next(pid for pid in pool if pid not in squad.ids)
    with pytest.raises(InfeasibleError, match="locked"):
        solve(squad, pool, preds, Settings(locked=frozenset({not_owned})))


def test_locked_and_banned_raises():
    squad, pool, preds = _setup()
    pid = next(iter(squad.ids))
    with pytest.raises(InfeasibleError, match="locked and banned"):
        solve(squad, pool, preds, Settings(locked=frozenset({pid}), banned=frozenset({pid})))


@pytest.mark.parametrize(
    ("kw", "match"),
    [({"horizon": 7}, "horizon"), ({"horizon": 0}, "horizon"), ({"decay": 0}, "decay"),
     ({"decay": 1.1}, "decay")],
)
def test_horizon_out_of_range_raises(kw, match):
    squad, pool, preds = _setup()
    with pytest.raises(InfeasibleError, match=match):
        solve(squad, pool, preds, Settings(**kw))


def test_chip_not_implemented_yet():
    squad, pool, preds = _setup()
    with pytest.raises(NotImplementedError):
        solve(squad, pool, preds, Settings(chip="bboost"))


def test_solve_on_600_player_pool():
    # Timing check: run with --durations=5; each solve should take < 2s.
    star = make_player(999, "MID", team_id=20, price=50)
    squad, pool, preds = _setup(star, per_team=(4, 10, 10, 6), overrides=_boost(999, 5.0))
    assert len(pool) == 601
    plan = solve(squad, pool, preds, Settings(allow_hits=True))
    assert plan.transfers_in == (999,)


def test_time_limited_solve_raises(monkeypatch):
    # CBC "Stopped on time" with an incumbent comes back as status Optimal but
    # sol_status IntegerFeasible; simulate that on top of a real solve.
    real_solve = pulp.LpProblem.solve

    def stopped_on_time(self, *args, **kwargs):
        status = real_solve(self, *args, **kwargs)
        self.sol_status = pulp.LpSolutionIntegerFeasible
        return status

    monkeypatch.setattr(pulp.LpProblem, "solve", stopped_on_time)
    squad, pool, preds = _setup()
    with pytest.raises(InfeasibleError, match="stopped before proving the best plan"):
        solve(squad, pool, preds, Settings())
