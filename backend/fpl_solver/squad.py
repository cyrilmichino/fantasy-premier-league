"""Derives a manager's current squad, selling prices and bank from the public
FPL history endpoints.

The public API only ever shows a manager's picks and bank as of the last
*finished* gameweek, so `load_squad` has to reconstruct what the manager is
actually transferring from next gameweek:

- Revert a Free Hit played in the last gameweek (its picks/bank are a
  one-gameweek blip; the real squad is the one before it).
- Recompute each player's selling price from the manager's own transfer
  history (what they paid), falling back to the player's price history when
  there's no matching transfer (e.g. a player held since before the earliest
  transfer on record).
- Apply any transfer(s) already made for the upcoming gameweek, since the
  picks/bank snapshot predates them.
"""

from __future__ import annotations

import httpx

from fpl_solver import rules
from fpl_solver.domain import OwnedPlayer, Player, SquadState
from fpl_solver.fpl_api import FplClient


def selling_price(purchase: int, now: int) -> int:
    """A price rise is realised at half its value, rounded down; a fall is taken in full."""
    if now > purchase:
        return purchase + (now - purchase) // 2
    return now


def chips_available(chips_used: list[dict], gw: int) -> frozenset[str]:
    """Returns available chips for the given gameweek.

    Each chip can be used once per half-season (GW1-19, GW20-38).
    Returns CHIPS minus the chips used in the same half as gw.
    """
    gw_in_first_half = gw < rules.SECOND_HALF_START
    chips_used_in_half = {
        chip["name"]
        for chip in chips_used
        if (chip["event"] < rules.SECOND_HALF_START) == gw_in_first_half
    }
    return rules.CHIPS - chips_used_in_half


def _transfer_order_key(transfer: dict) -> tuple[int, str]:
    return (transfer["event"], transfer.get("time", ""))


def _latest(transfers: list[dict]) -> dict:
    """The most recent of a list of transfers, ordered by (event, time)."""
    return max(transfers, key=_transfer_order_key)


def _price_from_history(client: FplClient, pid: int, started_event: int) -> int | None:
    try:
        history = client.element_summary(pid)["history"]
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return None
        raise
    if not history:
        return None
    at_or_before = [row for row in history if row["round"] <= started_event]
    if at_or_before:
        latest = max(at_or_before, key=lambda row: row["round"])
        return latest["value"]
    earliest = min(history, key=lambda row: row["round"])
    return earliest["value"]


def _last_known_price(transfers: list[dict], pid: int) -> int | None:
    """The cost FPL last charged/credited for `pid` in any of the manager's own
    transfers, regardless of event or Free Hit — a last-resort price for a
    player who has left the league and has no bootstrap entry or summary
    history, so there's nothing better to go on."""
    relevant = [t for t in transfers if t["element_in"] == pid or t["element_out"] == pid]
    if not relevant:
        return None
    latest = _latest(relevant)
    if latest["element_in"] == pid:
        return latest["element_in_cost"]
    return latest["element_out_cost"]


def _purchase_price(
    client: FplClient,
    pid: int,
    transfers: list[dict],
    next_gw: int,
    freehit_events: frozenset[int],
    started_event: int,
    players: dict[int, Player],
) -> int:
    candidates = [
        t
        for t in transfers
        if t["element_in"] == pid and t["event"] <= next_gw and t["event"] not in freehit_events
    ]
    if candidates:
        latest = _latest(candidates)
        return latest["element_in_cost"]

    from_history = _price_from_history(client, pid, started_event)
    if from_history is not None:
        return from_history
    if pid in players:
        return players[pid].price

    last_known = _last_known_price(transfers, pid)
    if last_known is not None:
        return last_known
    raise ValueError(f"No price known for player {pid}")


def load_squad(
    client: FplClient,
    team_id: int,
    players: dict[int, Player],
    next_gw: int,
    free_transfers: int,
) -> SquadState:
    entry = client.entry(team_id)
    started_event = entry["started_event"]
    if started_event >= next_gw:
        raise ValueError(
            f"Team {team_id} has no completed gameweek yet; import is available "
            f"after the GW{next_gw} deadline"
        )

    history = client.entry_history(team_id)
    transfers = client.entry_transfers(team_id)

    latest = next_gw - 1
    freehit_events = frozenset(
        chip["event"] for chip in history.get("chips", []) if chip["name"] == "freehit"
    )
    source_gw = latest
    while source_gw in freehit_events:
        source_gw -= 1

    pids = [pick["element"] for pick in client.entry_picks(team_id, source_gw)["picks"]]
    try:
        bank = next(row["bank"] for row in history["current"] if row["event"] == source_gw)
    except StopIteration:
        raise ValueError(f"Team {team_id} has no bank data for GW{source_gw}") from None

    owned: dict[int, OwnedPlayer] = {}
    for pid in pids:
        purchase = _purchase_price(
            client, pid, transfers, next_gw, freehit_events, started_event, players
        )
        now = players[pid].price if pid in players else purchase
        owned[pid] = OwnedPlayer(
            player_id=pid, purchase_price=purchase, selling_price=selling_price(purchase, now)
        )

    pending = sorted(
        (t for t in transfers if t["event"] == next_gw),
        key=_transfer_order_key,
    )
    for t in pending:
        out_pid, in_pid = t["element_out"], t["element_in"]
        owned.pop(out_pid, None)
        # The transfer record carries the exact amount FPL charged/credited;
        # our own selling-price estimate may differ and is not what happened.
        bank += t["element_out_cost"] - t["element_in_cost"]
        owned[in_pid] = OwnedPlayer(
            player_id=in_pid,
            purchase_price=t["element_in_cost"],
            selling_price=t["element_in_cost"],
        )

    return SquadState(
        team_id=team_id,
        next_gw=next_gw,
        players=tuple(owned.values()),
        bank=bank,
        free_transfers=free_transfers,
        chips_available=chips_available(history.get("chips", []), next_gw),
    )
