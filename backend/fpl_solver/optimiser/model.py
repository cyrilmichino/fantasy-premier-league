"""The single ILP solve: pick this gameweek's transfers that maximise decayed
expected points over the horizon, then read the solution back as a `Plan`."""

from collections.abc import Sequence

import pulp

from fpl_solver import rules
from fpl_solver.domain import Player, Prediction, SquadState
from fpl_solver.optimiser.types import InfeasibleError, Plan, Settings, SolverTimeout

CHIP_NAMES = {
    "wildcard": "Wildcard",
    "freehit": "Free Hit",
    "bboost": "Bench Boost",
    "3xc": "Triple Captain",
}


def solve(
    squad: SquadState,
    players: dict[int, Player],
    predictions: list[Prediction],
    settings: Settings,
    *,
    exclude: Sequence[frozenset[int]] = (),
    force_roll: bool = False,
) -> Plan:
    validate(squad, players, settings)
    g0 = squad.next_gw
    chip = settings.chip
    unlimited = chip in ("wildcard", "freehit")  # free transfers without limit, no hits
    horizon = 1 if chip == "freehit" else settings.horizon
    gws = range(g0, min(g0 + horizon - 1, rules.LAST_GAMEWEEK) + 1)
    _check_coverage(players, predictions, gws)
    xp = {(p.player_id, p.gameweek): p.xp for p in predictions if p.gameweek in gws}
    weight = {g: settings.decay ** (g - g0) for g in gws}
    cap_bonus = {g: rules.CAPTAIN_MULTIPLIER - 1 for g in gws}
    if chip == "3xc":
        cap_bonus[g0] = rules.TRIPLE_CAPTAIN_MULTIPLIER - 1

    def points(p, g, in_xi, is_cap, in_squad, eps=0.0):
        """Points for p at g; Bench Boost scores the whole squad (eps steers the shown XI)."""
        played = in_squad + eps * in_xi if chip == "bboost" and g == g0 else in_xi
        return xp.get((p, g), 0.0) * (played + cap_bonus[g] * is_cap)

    sell = {o.player_id: o.selling_price for o in squad.players}
    owned = squad.ids
    # Unowned players we may not buy get no `in` variable (equivalent to fixing it at 0).
    buyable = [
        p.id
        for p in players.values()
        if p.id not in owned
        and p.id not in settings.banned
        and p.chance_next >= settings.min_play_prob
    ]
    cands = sorted(owned) + buyable

    prob = pulp.LpProblem("fpl", pulp.LpMaximize)
    buy = {p: prob.add_variable(f"in_{p}", cat="Binary") for p in buyable}
    out = {
        # Integer, not Binary: PuLP resets a Binary's bounds to 0-1, which would unlock it.
        p: prob.add_variable(f"out_{p}", 0, 0 if p in settings.locked else 1, cat="Integer")
        for p in owned
    }
    x = {p: 1 - out[p] for p in owned} | {p: buy[p] for p in buyable}
    s = {(p, g): prob.add_variable(f"s_{p}_{g}", cat="Binary") for p in cands for g in gws}
    c = {(p, g): prob.add_variable(f"c_{p}_{g}", cat="Binary") for p in cands for g in gws}
    max_hits = settings.max_hits if settings.allow_hits and not unlimited else 0
    h = prob.add_variable("h", 0, max_hits, cat="Integer")

    prob += (
        pulp.lpSum(
            weight[g] * points(p, g, s[p, g], c[p, g], x[p], eps=0.001)
            for p in cands
            for g in gws
        )
        - rules.HIT_COST * h
    )

    # Squad: position quotas and club limit.
    for pos, quota in rules.SQUAD_QUOTA.items():
        prob += pulp.lpSum(x[p] for p in cands if players[p].position == pos) == quota
    for club in {players[p].team_id for p in cands}:
        prob += pulp.lpSum(x[p] for p in cands if players[p].team_id == club) <= rules.CLUB_LIMIT

    # Budget and transfers.
    prob += (
        pulp.lpSum(players[p].price * buy[p] for p in buyable)
        - pulp.lpSum(sell[p] * out[p] for p in owned)
        <= squad.bank
    )
    n_in = pulp.lpSum(buy.values())
    prob += n_in == pulp.lpSum(out.values())
    if not unlimited:
        prob += n_in <= squad.free_transfers + h
    if force_roll:
        prob += n_in == 0

    # Lineup and captain per gameweek.
    for g in gws:
        for p in cands:
            prob += s[p, g] <= x[p]
            prob += c[p, g] <= s[p, g]
        prob += pulp.lpSum(s[p, g] for p in cands) == 11
        prob += pulp.lpSum(c[p, g] for p in cands) == 1
        for pos in rules.XI_MIN:
            starters = pulp.lpSum(s[p, g] for p in cands if players[p].position == pos)
            prob += starters >= rules.XI_MIN[pos]
            prob += starters <= rules.XI_MAX[pos]

    # Exclude cuts: the resulting squad must differ from each earlier plan's squad.
    for prior in exclude:
        prob += (
            pulp.lpSum(1 - x[p] if p in x else 1 for p in prior)
            + pulp.lpSum(x[p] for p in x if p not in prior)
            >= 1
        )

    # shortcut: runs the CBC binary bundled with PuLP 3 (PULP_CBC_CMD is deprecated),
    # PuLP 4.0 drops it; switch to pulp[cbc] and plain COIN_CMD() then.
    solver = pulp.COIN_CMD(path=pulp.apis.coin_api.pulp_cbc_path, msg=False, timeLimit=20)
    status = prob.solve(solver)
    if pulp.LpStatus[status] != "Optimal":
        raise InfeasibleError(f"no feasible plan (solver status: {pulp.LpStatus[status]})")
    # A time-limited stop with an incumbent still reports status Optimal; sol_status tells.
    if prob.sol_status != pulp.LpSolutionOptimal:
        raise SolverTimeout("solver stopped before proving the best plan; try a shorter horizon")

    def on(var) -> bool:
        return round(var.value()) == 1

    transfers_in = tuple(sorted(p for p in buyable if on(buy[p])))
    transfers_out = tuple(sorted(p for p in owned if on(out[p])))
    hits = round(h.value())
    squad_after = (owned - set(transfers_out)) | set(transfers_in)
    xp_by_gw = {
        g: sum(points(p, g, on(s[p, g]), on(c[p, g]), p in squad_after) for p in cands)
        for g in gws
    }
    xi = {p for p in squad_after if on(s[p, g0])}
    captain = next(p for p in xi if on(c[p, g0]))

    def by_xp(p: int) -> tuple[float, int]:
        return (-xp.get((p, g0), 0.0), p)

    bench_gk = [p for p in squad_after - xi if players[p].position == "GK"]
    bench_out = sorted((p for p in squad_after - xi if players[p].position != "GK"), key=by_xp)
    order = list(rules.SQUAD_QUOTA)
    return Plan(
        transfers_out=transfers_out,
        transfers_in=transfers_in,
        hits=hits,
        bank_after=squad.bank
        - sum(players[p].price for p in transfers_in)
        + sum(sell[p] for p in transfers_out),
        xp_by_gw=xp_by_gw,
        net_xp=sum(weight[g] * v for g, v in xp_by_gw.items()) - rules.HIT_COST * hits,
        starting_xi=tuple(sorted(xi, key=lambda p: (order.index(players[p].position), p))),
        bench=tuple(bench_gk + bench_out),
        captain=captain,
        vice=min(xi - {captain}, key=by_xp),
    )


def validate(squad: SquadState, players: dict[int, Player], settings: Settings) -> None:
    if not 1 <= settings.horizon <= 6:
        raise InfeasibleError(f"horizon must be 1-6, got {settings.horizon}")
    if not 0 < settings.decay <= 1:
        raise InfeasibleError(f"decay must be in (0, 1], got {settings.decay}")
    if missing := squad.ids - players.keys():
        raise InfeasibleError(f"player {min(missing)} in your squad is missing from FPL's player list")
    if settings.chip is not None and settings.chip not in squad.chips_available:
        raise InfeasibleError(f"{CHIP_NAMES[settings.chip]} already used this half-season")
    if stray := settings.locked - squad.ids:
        raise InfeasibleError(f"locked players not in the squad: {sorted(stray)}")
    if both := settings.locked & settings.banned:
        raise InfeasibleError(f"players both locked and banned: {sorted(both)}")


def _check_coverage(players: dict[int, Player], predictions: list[Prediction], gws) -> None:
    """A gameweek is covered when at least half the player pool has a prediction for it."""
    seen = {(p.player_id, p.gameweek) for p in predictions if p.player_id in players}
    covered = [g for g in gws if 2 * sum(gw == g for _, gw in seen) >= len(players)]
    if len(covered) < len(gws):
        names = ", ".join(f"GW{g}" for g in covered) or "no gameweek in the horizon"
        run = next((i for i, g in enumerate(gws) if g not in covered), len(gws))
        hint = f"; try --horizon {run}" if run else ""
        raise InfeasibleError(f"source covers {names} only{hint}")
