"""`python -m fpl_solver plan [--team-id N] --free-transfers N`: imports a
manager's squad, fetches predictions and prints the roll baseline, up to
`settings.plans` alternatives, and a recommendation."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace
from pathlib import Path

import httpx

from fpl_solver.domain import Player
from fpl_solver.fpl_api import (
    USER_AGENT,
    FplClient,
    FplUnavailable,
    TeamNotFound,
    next_gameweek,
    parse_gameweeks,
    parse_players,
)
from fpl_solver.optimiser.plans import plan_options
from fpl_solver.optimiser.types import InfeasibleError, Plan, Settings
from fpl_solver.rules import CHIPS, LAST_GAMEWEEK
from fpl_solver.sources.base import SourceError
from fpl_solver.sources.registry import SOURCE_IDS, fetch_predictions
from fpl_solver.squad import load_squad


def _checked(cast, ok, what: str):
    """An argparse `type` that casts, then rejects values failing `ok`."""

    def parse(text: str):
        value = cast(text)
        if not ok(value):
            raise argparse.ArgumentTypeError(f"must be {what}, got {text}")
        return value

    parse.__name__ = cast.__name__  # argparse names the cast in "invalid int value"
    return parse


DOTENV_PATH = Path(__file__).resolve().parents[1] / ".env"  # backend/.env, wherever the CLI runs from


def _read_dotenv(path: Path) -> dict[str, str]:
    """KEY=VALUE lines (optional `export`, quotes and trailing `# comment`); never touches os.environ."""
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        key = key.strip()
        if sep and key and not key.startswith("#"):
            values[key] = value.split(" #")[0].strip().strip("\"'")
    return values


def _build_parser(dotenv: dict[str, str]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fpl_solver")
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan = subparsers.add_parser("plan")
    saved = os.environ.get("FPL_TEAM_ID") or dotenv.get("FPL_TEAM_ID") or None
    if saved is not None and not saved.isdigit():
        parser.error(f"FPL_TEAM_ID must be a number, got {saved!r} (from the environment or {DOTENV_PATH})")
    plan.add_argument(
        "--team-id",
        type=int,
        default=int(saved) if saved else None,
        required=saved is None,
        help="defaults to FPL_TEAM_ID from the environment or backend/.env",
    )
    plan.add_argument("--free-transfers", type=int, required=True, choices=range(6))
    plan.add_argument("--source", choices=SOURCE_IDS, default="consensus")
    plan.add_argument("--horizon", type=int, choices=range(1, 7), default=5)
    plan.add_argument("--decay", type=_checked(float, lambda v: 0 < v <= 1, "in (0, 1]"), default=0.9)
    plan.add_argument("--chip", choices=sorted(CHIPS), default=None)
    plan.add_argument("--allow-hits", action="store_true")
    plan.add_argument("--max-hits", type=_checked(int, lambda v: v >= 0, ">= 0"), default=1)
    plan.add_argument("--min-gain", type=_checked(float, lambda v: v >= 0, ">= 0"), default=1.0)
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
    args = _build_parser(_read_dotenv(DOTENV_PATH)).parse_args(argv)

    owns_client = client is None
    owns_http = http is None
    client = client or FplClient()
    http = http or httpx.Client(timeout=15, headers={"User-Agent": USER_AGENT})

    try:
        bootstrap = client.bootstrap()
        players = parse_players(bootstrap)

        try:
            # `next_gameweek` raises ValueError("season finished") once the season has no
            # upcoming gameweek left; `load_squad` raises ValueError for a team with no
            # completed gameweek yet. Both map to exit 2, same as `TeamNotFound` below.
            next_gw = next_gameweek(parse_gameweeks(bootstrap)).id
            squad = load_squad(client, args.team_id, players, next_gw, args.free_transfers)
        except json.JSONDecodeError:
            raise  # a ValueError too, but a bad FPL response: exit 3 below
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2

        if args.bank is not None:
            squad = replace(squad, bank=round(args.bank * 10))

        horizon = 1 if args.chip == "freehit" else args.horizon  # what solve() uses
        gws = range(next_gw, min(next_gw + horizon - 1, LAST_GAMEWEEK) + 1)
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
    except (httpx.HTTPError, json.JSONDecodeError) as exc:
        print(f"FPL returned an unexpected response ({type(exc).__name__})", file=sys.stderr)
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

    print(f"GW{next_gw} · {args.source} · horizon {horizon} · decay {args.decay}")
    print(f"Bank {_format_price(squad.bank)} · {squad.free_transfers} free transfers")
    _print_plan("ROLL", result.roll, players)
    for i, plan in enumerate(result.plans, start=1):
        _print_plan(f"PLAN {i}", plan, players)
    recommendation = "ROLL" if result.recommend_roll else "PLAN 1"
    print(f"Recommendation: {recommendation}")

    return 0
