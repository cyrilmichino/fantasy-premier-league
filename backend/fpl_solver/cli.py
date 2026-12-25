"""`python -m fpl_solver plan --team-id N --free-transfers N`: imports a
manager's squad, fetches predictions and prints the roll baseline, up to
`settings.plans` alternatives, and a recommendation."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace

import httpx

from fpl_solver.domain import Chip, Player
from fpl_solver.fpl_api import (
    FplClient,
    FplUnavailable,
    TeamNotFound,
    next_gameweek,
    parse_gameweeks,
    parse_players,
)
from fpl_solver.optimiser.plans import plan_options
from fpl_solver.optimiser.types import InfeasibleError, Plan, Settings
from fpl_solver.rules import LAST_GAMEWEEK
from fpl_solver.sources.base import SourceError
from fpl_solver.sources.registry import SOURCE_IDS, fetch_predictions
from fpl_solver.squad import load_squad

_USER_AGENT = "fpl-solver/0.1"
_CHIPS: tuple[Chip, ...] = ("wildcard", "freehit", "bboost", "3xc")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fpl_solver")
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan = subparsers.add_parser("plan")
    plan.add_argument("--team-id", type=int, required=True)
    plan.add_argument("--free-transfers", type=int, required=True, choices=range(6))
    plan.add_argument("--source", choices=SOURCE_IDS, default="consensus")
    plan.add_argument("--horizon", type=int, default=5)
    plan.add_argument("--decay", type=float, default=0.9)
    plan.add_argument("--chip", choices=_CHIPS, default=None)
    plan.add_argument("--allow-hits", action="store_true")
    plan.add_argument("--max-hits", type=int, default=1)
    plan.add_argument("--min-gain", type=float, default=1.0)
    plan.add_argument("--lock", type=int, action="append", default=[], dest="locked")
    plan.add_argument("--ban", type=int, action="append", default=[], dest="banned")
    plan.add_argument("--bank", type=float, default=None)
    return parser


def _format_price(tenths: int) -> str:
    return f"£{tenths / 10:.1f}m"


def _format_player(player: Player) -> str:
    return f"{player.web_name} ({player.team_short})"


def _format_side(ids: tuple[int, ...], players: dict[int, Player]) -> str:
    return ", ".join(f"{_format_player(players[p])} {_format_price(players[p].price)}" for p in ids)


def _print_plan(label: str, plan: Plan, players: dict[int, Player]) -> None:
    if not plan.transfers_in:
        print(f"{label:<8} net {plan.net_xp:.1f}")
        return

    sign = "+" if plan.gain >= 0 else ""
    out_str = _format_side(plan.transfers_out, players)
    in_str = _format_side(plan.transfers_in, players)
    print(
        f"{label}  {sign}{plan.gain:.1f}  OUT {out_str} → IN {in_str}   "
        f"{plan.hits} hits  bank {_format_price(plan.bank_after)}  "
        f"C {players[plan.captain].web_name}  V {players[plan.vice].web_name}"
    )


def main(
    argv: list[str] | None = None,
    *,
    client: FplClient | None = None,
    http: httpx.Client | None = None,
) -> int:
    args = _build_parser().parse_args(argv)

    owns_client = client is None
    owns_http = http is None
    client = client or FplClient()
    http = http or httpx.Client(timeout=15, headers={"User-Agent": _USER_AGENT})

    try:
        bootstrap = client.bootstrap()
        players = parse_players(bootstrap)

        try:
            # `next_gameweek` raises ValueError("season finished") once the season has no
            # upcoming gameweek left; `load_squad` raises ValueError for a team with no
            # completed gameweek yet. Both map to exit 2, same as `TeamNotFound` below.
            next_gw = next_gameweek(parse_gameweeks(bootstrap)).id
            squad = load_squad(client, args.team_id, players, next_gw, args.free_transfers)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2

        if args.bank is not None:
            squad = replace(squad, bank=round(args.bank * 10))

        gws = range(next_gw, min(next_gw + args.horizon - 1, LAST_GAMEWEEK) + 1)
        predictions = fetch_predictions(args.source, gws, client=client, http=http)

        settings = Settings(
            horizon=args.horizon,
            decay=args.decay,
            chip=args.chip,
            allow_hits=args.allow_hits,
            max_hits=args.max_hits,
            min_gain=args.min_gain,
            locked=frozenset(args.locked),
            banned=frozenset(args.banned),
        )
        result = plan_options(squad, players, predictions, settings)
    except TeamNotFound:
        print(f"No team {args.team_id} exists this season", file=sys.stderr)
        return 2
    except FplUnavailable as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except SourceError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except InfeasibleError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    finally:
        if owns_client:
            client.close()
        if owns_http:
            http.close()

    print(f"GW{next_gw} · {args.source} · horizon {args.horizon} · decay {args.decay}")
    print(f"Bank {_format_price(squad.bank)} · {squad.free_transfers} free transfers")
    _print_plan("ROLL", result.roll, players)
    for i, plan in enumerate(result.plans, start=1):
        _print_plan(f"PLAN {i}", plan, players)
    recommendation = "ROLL" if result.recommend_roll else "PLAN 1"
    print(f"Recommendation: {recommendation}")

    return 0
