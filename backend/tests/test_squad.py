import httpx
import pytest

from fpl_solver.fpl_api import FplClient, FplUnavailable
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


def test_free_hit_in_both_halves_steps_back_through_both():
    # A manager can Free Hit once per half (GW1-19, GW20-38). Free-hitting in
    # both GW19 and GW20 means the real squad is the one from GW18, not GW19.
    pool = make_pool()
    ids_gw18 = list(pool.keys())[:15]
    ids_gw19_freehit = list(pool.keys())[20:35]
    ids_gw20_freehit = list(pool.keys())[40:55]
    handler = make_entry_responses(
        1,
        picks={18: ids_gw18, 19: ids_gw19_freehit, 20: ids_gw20_freehit},
        bank={18: 15, 19: 3, 20: 0},
        chips=[{"name": "freehit", "event": 19}, {"name": "freehit", "event": 20}],
    )
    client = _client(handler)

    squad = load_squad(client, team_id=1, players=pool, next_gw=21, free_transfers=1)

    assert squad.ids == frozenset(ids_gw18)
    assert squad.bank == 15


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


def test_pending_transfers_applied_in_time_order_not_api_order():
    # FPL's transfers/ endpoint returns newest first. A chained same-GW
    # transfer (A->B then B->C) must be applied oldest-first, or B's "out"
    # leg runs before it was ever "in", leaving both B and C in the squad.
    pool = make_pool()
    ids = list(pool.keys())
    initial_ids = ids[:15]
    a_pid = initial_ids[0]
    b_pid = ids[20]
    c_pid = ids[21]
    handler = make_entry_responses(
        1,
        picks={9: initial_ids},
        bank={9: 10},
        transfers=[
            {  # listed first (newest-first API order) but happened second
                "element_in": c_pid,
                "element_in_cost": 58,
                "element_out": b_pid,
                "element_out_cost": 54,
                "event": 10,
                "time": "2024-11-02T12:00:00Z",
            },
            {  # listed second but happened first
                "element_in": b_pid,
                "element_in_cost": 52,
                "element_out": a_pid,
                "element_out_cost": 50,
                "event": 10,
                "time": "2024-11-01T12:00:00Z",
            },
        ],
    )
    client = _client(handler)

    squad = load_squad(client, team_id=1, players=pool, next_gw=10, free_transfers=1)

    assert len(squad.players) == 15
    assert squad.ids == (frozenset(initial_ids) - {a_pid}) | {c_pid}
    assert a_pid not in squad.ids
    assert b_pid not in squad.ids
    assert squad.bank == 4


def test_pending_transfer_bank_uses_transfer_record_cost_not_estimate():
    # The bank delta on a pending sale must use the exact amount the
    # transfer record says FPL credited, not our own selling-price estimate.
    out_pid, in_pid = 101, 102
    players = {
        out_pid: make_player(out_pid, "MID", team_id=1, price=56),
        in_pid: make_player(in_pid, "MID", team_id=2, price=55),
    }
    handler = make_entry_responses(
        1,
        picks={9: [out_pid]},
        bank={9: 10},
        transfers=[
            {  # historical buy, establishes out_pid's purchase price at 50
                "element_in": out_pid,
                "element_in_cost": 50,
                "element_out": 999,
                "element_out_cost": 48,
                "event": 5,
                "time": "2024-10-01T18:30:00Z",
            },
            {  # pending sale: our selling_price estimate would be 53, but
                # the transfer record says FPL actually credited 54
                "element_in": in_pid,
                "element_in_cost": 55,
                "element_out": out_pid,
                "element_out_cost": 54,
                "event": 10,
                "time": "2024-11-01T18:30:00Z",
            },
        ],
    )
    client = _client(handler)

    squad = load_squad(client, team_id=1, players=players, next_gw=10, free_transfers=2)

    assert squad.ids == frozenset({in_pid})
    assert squad.bank == 9


# --- unpriced teams / gameweeks ---------------------------------------------


def test_team_with_no_completed_gameweek_raises_clear_error():
    handler = make_entry_responses(1, started_event=10, picks={}, bank={})
    client = _client(handler)

    with pytest.raises(ValueError, match="has no completed gameweek yet"):
        load_squad(client, team_id=1, players={}, next_gw=10, free_transfers=1)


def test_preseason_team_raises_clear_error():
    handler = make_entry_responses(1, started_event=1, picks={}, bank={})
    client = _client(handler)

    with pytest.raises(ValueError, match="GW1"):
        load_squad(client, team_id=1, players={}, next_gw=1, free_transfers=1)


def test_missing_bank_data_raises_clear_error_not_stopiteration():
    pool = make_pool()
    ids = list(pool.keys())[:15]
    handler = make_entry_responses(1, picks={9: ids}, bank={})
    client = _client(handler)

    with pytest.raises(ValueError, match="GW9"):
        load_squad(client, team_id=1, players=pool, next_gw=10, free_transfers=1)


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


def test_purchase_price_from_element_summary_nearest_earlier_round():
    # Blank at started_event (round 4): must use the latest row at or before
    # it (round 2), not the earliest row in the whole history (round 1).
    pid = 403
    players = {pid: make_player(pid, "MID", team_id=1, price=70)}
    handler = make_entry_responses(
        1,
        started_event=4,
        picks={9: [pid]},
        bank={9: 0},
        element_summaries={
            pid: [
                {"round": 1, "value": 40},
                {"round": 2, "value": 45},
                {"round": 5, "value": 60},
                {"round": 6, "value": 65},
            ]
        },
    )
    client = _client(handler)

    squad = load_squad(client, team_id=1, players=players, next_gw=10, free_transfers=1)

    owned = next(p for p in squad.players if p.player_id == pid)
    assert owned.purchase_price == 45
    assert owned.selling_price == selling_price(45, 70)


def test_element_summary_404_falls_back_to_current_price():
    pid = 404
    players = {pid: make_player(pid, "MID", team_id=1, price=66)}
    handler = make_entry_responses(1, picks={9: [pid]}, bank={9: 0})  # no summary entry -> 404

    client = _client(handler)

    squad = load_squad(client, team_id=1, players=players, next_gw=10, free_transfers=1)

    owned = next(p for p in squad.players if p.player_id == pid)
    assert owned.purchase_price == 66


def test_element_summary_403_propagates_instead_of_treated_as_no_history():
    pid = 405
    handler = make_entry_responses(
        1, picks={9: [pid]}, bank={9: 0}, element_summary_errors={pid: 403}
    )
    client = _client(handler)

    with pytest.raises(httpx.HTTPStatusError):
        load_squad(client, team_id=1, players={}, next_gw=10, free_transfers=1)


def test_element_summary_429_raises_unavailable_not_treated_as_no_history():
    pid = 406
    handler = make_entry_responses(
        1, picks={9: [pid]}, bank={9: 0}, element_summary_errors={pid: 429}
    )
    client = _client(handler)

    with pytest.raises(FplUnavailable):
        load_squad(client, team_id=1, players={}, next_gw=10, free_transfers=1)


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
