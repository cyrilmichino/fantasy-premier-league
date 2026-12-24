import httpx
import pytest

from fpl_solver.fpl_api import FplClient
from fpl_solver.squad import chips_available, load_squad, selling_price
from tests.factories import make_entry_responses, make_player, make_pool

BASE_URL = "https://example.com/api/"


def _client(handler) -> FplClient:
    return FplClient(http=httpx.Client(transport=httpx.MockTransport(handler)), base_url=BASE_URL)


# --- selling_price ---------------------------------------------------------


def test_selling_price_rise_rounds_down():
    assert selling_price(purchase=50, now=53) == 51


def test_selling_price_after_fall_is_current():
    assert selling_price(purchase=50, now=48) == 48


# --- load_squad --------------------------------------------------------


def test_load_squad_uses_latest_picks_and_bank():
    pool = make_pool()
    ids = list(pool.keys())[:15]
    handler = make_entry_responses(1, picks={9: ids}, bank={9: 7})
    client = _client(handler)

    squad = load_squad(client, team_id=1, players=pool, next_gw=10, free_transfers=1)

    assert squad.ids == frozenset(ids)
    assert squad.bank == 7
    assert squad.next_gw == 10
    assert squad.free_transfers == 1


def test_purchase_price_from_transfer_history():
    pid = 101
    players = {pid: make_player(pid, "MID", team_id=1, price=64)}
    handler = make_entry_responses(
        1,
        picks={9: [pid]},
        bank={9: 0},
        transfers=[
            {
                "element_in": pid,
                "element_in_cost": 60,
                "element_out": 999,
                "element_out_cost": 50,
                "event": 5,
                "time": "2024-10-01T18:30:00Z",
            }
        ],
    )
    client = _client(handler)

    squad = load_squad(client, team_id=1, players=players, next_gw=10, free_transfers=1)

    owned = next(p for p in squad.players if p.player_id == pid)
    assert owned.purchase_price == 60
    assert owned.selling_price == 62


def test_free_hit_last_gw_restores_previous_squad_and_bank():
    pool = make_pool()
    ids_gw8 = list(pool.keys())[:15]
    ids_gw9_freehit = list(pool.keys())[20:35]
    handler = make_entry_responses(
        1,
        picks={8: ids_gw8, 9: ids_gw9_freehit},
        bank={8: 12, 9: 0},
        chips=[{"name": "freehit", "event": 9}],
    )
    client = _client(handler)

    squad = load_squad(client, team_id=1, players=pool, next_gw=10, free_transfers=1)

    assert squad.ids == frozenset(ids_gw8)
    assert squad.bank == 12


def test_pending_transfers_applied():
    out_pid, in_pid = 101, 102
    players = {
        out_pid: make_player(out_pid, "MID", team_id=1, price=50),
        in_pid: make_player(in_pid, "MID", team_id=2, price=55),
    }
    handler = make_entry_responses(
        1,
        picks={9: [out_pid]},
        bank={9: 10},
        transfers=[
            {
                "element_in": in_pid,
                "element_in_cost": 55,
                "element_out": out_pid,
                "element_out_cost": 50,
                "event": 10,
                "time": "2024-11-01T18:30:00Z",
            }
        ],
    )
    client = _client(handler)

    squad = load_squad(client, team_id=1, players=players, next_gw=10, free_transfers=2)

    assert squad.ids == frozenset({in_pid})
    assert squad.bank == 5
    assert squad.free_transfers == 2


# --- element_summary fallback chain ---------------------------------------


def test_purchase_price_from_element_summary_at_started_event():
    pid = 401
    players = {pid: make_player(pid, "MID", team_id=1, price=70)}
    handler = make_entry_responses(
        1,
        started_event=3,
        picks={9: [pid]},
        bank={9: 0},
        element_summaries={
            pid: [
                {"round": 1, "value": 50},
                {"round": 2, "value": 55},
                {"round": 3, "value": 58},
                {"round": 4, "value": 62},
            ]
        },
    )
    client = _client(handler)

    squad = load_squad(client, team_id=1, players=players, next_gw=10, free_transfers=1)

    owned = next(p for p in squad.players if p.player_id == pid)
    assert owned.purchase_price == 58
    assert owned.selling_price == selling_price(58, 70)


def test_purchase_price_from_element_summary_earliest_row_fallback():
    pid = 402
    players = {pid: make_player(pid, "MID", team_id=1, price=70)}
    handler = make_entry_responses(
        1,
        started_event=1,  # no row for round 1 below: must fall back to the earliest round present
        picks={9: [pid]},
        bank={9: 0},
        element_summaries={
            pid: [
                {"round": 5, "value": 60},
                {"round": 3, "value": 55},  # out of order, to prove it's picked by round, not position
            ]
        },
    )
    client = _client(handler)

    squad = load_squad(client, team_id=1, players=players, next_gw=10, free_transfers=1)

    owned = next(p for p in squad.players if p.player_id == pid)
    assert owned.purchase_price == 55
    assert owned.selling_price == selling_price(55, 70)


# --- unknown players (left the league) ------------------------------------


def test_unknown_player_uses_last_known_transfer_price():
    pid = 201
    handler = make_entry_responses(
        1,
        picks={9: [pid]},
        bank={9: 0},
        transfers=[
            {
                "element_in": 999,
                "element_in_cost": 999,
                "element_out": pid,
                "element_out_cost": 48,
                "event": 5,
                "time": "2024-09-01T18:30:00Z",
            }
        ],
    )
    client = _client(handler)

    squad = load_squad(client, team_id=1, players={}, next_gw=10, free_transfers=1)

    owned = next(p for p in squad.players if p.player_id == pid)
    assert owned.purchase_price == 48
    assert owned.selling_price == 48


def test_unknown_player_with_no_price_anywhere_raises():
    pid = 301
    handler = make_entry_responses(1, picks={9: [pid]}, bank={9: 0})
    client = _client(handler)

    with pytest.raises(ValueError, match=str(pid)):
        load_squad(client, team_id=1, players={}, next_gw=10, free_transfers=1)


# --- chips_available -------------------------------------------------------


def test_used_chip_unavailable_in_same_half():
    used = [{"name": "wildcard", "event": 5}]
    assert "wildcard" not in chips_available(used, gw=12)
    assert "freehit" in chips_available(used, gw=12)


def test_chips_reset_in_second_half():
    used = [{"name": "wildcard", "event": 5}]
    assert "wildcard" in chips_available(used, gw=21)


def test_gw19_is_first_half_gw20_is_second():
    used = [{"name": "wildcard", "event": 19}]
    assert "wildcard" not in chips_available(used, gw=19)
    assert "wildcard" in chips_available(used, gw=20)
