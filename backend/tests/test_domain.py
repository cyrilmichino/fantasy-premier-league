import dataclasses

import pytest

from fpl_solver import rules
from fpl_solver.domain import Gameweek, OwnedPlayer, Player, Prediction, SquadState
from tests.factories import (
    flat_predictions,
    make_bootstrap,
    make_player,
    make_pool,
    make_squad,
)


def test_pool_has_enough_players_per_position():
    pool = make_pool()
    assert sum(p.position == "GK" for p in pool.values()) == 40


def test_squad_ids():
    pool = make_pool()
    squad = make_squad(pool, [1, 2, 3])
    assert squad.ids == frozenset({1, 2, 3})


def test_pool_counts_per_position_and_team():
    pool = make_pool()
    assert len(pool) == 20 * (2 + 5 + 5 + 3)
    assert sum(p.position == "DEF" for p in pool.values()) == 100
    assert sum(p.position == "MID" for p in pool.values()) == 100
    assert sum(p.position == "FWD" for p in pool.values()) == 60


def test_pool_ids_sequential_team_first_gk_first():
    pool = make_pool()
    assert list(pool.keys()) == list(range(1, len(pool) + 1))
    first = pool[1]
    assert first.team_id == 1
    assert first.position == "GK"
    assert first.price == 50


def test_make_player_defaults():
    player = make_player(7, "MID", team_id=3)
    assert player.status == "a"
    assert player.chance_next == 1.0
    assert player.web_name == "P7"
    assert player.full_name == "Player 7"
    assert player.team_short == "T03"
    assert player.price == 50


def test_make_player_overrides():
    player = make_player(7, "MID", team_id=3, status="i", chance_next=0.5)
    assert player.status == "i"
    assert player.chance_next == 0.5


def test_dataclasses_are_frozen():
    player = make_player(1, "GK", team_id=1)
    with pytest.raises(dataclasses.FrozenInstanceError):
        player.price = 999  # type: ignore[misc]


def test_make_squad_prices_and_chips_default():
    pool = make_pool()
    squad = make_squad(pool, [1, 2, 3])
    for owned in squad.players:
        assert isinstance(owned, OwnedPlayer)
        assert owned.purchase_price == pool[owned.player_id].price
        assert owned.selling_price == pool[owned.player_id].price
    assert squad.chips_available == rules.CHIPS
    assert squad.bank == 0
    assert squad.free_transfers == 1
    assert squad.next_gw == 10


def test_flat_predictions_basic_and_overrides():
    ids = [1, 2]
    preds = flat_predictions(ids, [10, 11], xp=2.0, overrides={(1, 10): 5.5})
    assert len(preds) == 4
    by_key = {(p.player_id, p.gameweek): p for p in preds}
    assert by_key[(1, 10)].xp == 5.5
    assert by_key[(1, 11)].xp == 2.0
    assert by_key[(2, 10)].xp == 2.0
    assert all(isinstance(p, Prediction) for p in preds)
    assert all(p.play_prob is None for p in preds)


def test_make_bootstrap_shape():
    pool = make_pool()
    bootstrap = make_bootstrap(pool, gw_next=10)

    assert set(bootstrap.keys()) == {"elements", "teams", "events"}

    first = bootstrap["elements"][0]
    assert first["id"] == 1
    assert first["element_type"] == 1
    assert first["now_cost"] == 50
    assert first["chance_of_playing_next_round"] is None
    assert first["ep_next"] == "2.0"
    assert first["status"] == "a"

    assert len(bootstrap["teams"]) == 20
    assert {t["id"] for t in bootstrap["teams"]} == set(range(1, 21))

    events = {e["id"]: e for e in bootstrap["events"]}
    assert len(events) == 38
    assert events[9]["finished"] is True
    assert events[9]["is_current"] is True
    assert events[10]["finished"] is False
    assert events[10]["is_next"] is True
    assert events[10]["is_current"] is False
    assert events[11]["finished"] is False
    for e in events.values():
        assert e["deadline_time"].endswith("Z")


def test_domain_types_construct():
    from datetime import UTC, datetime

    gw = Gameweek(
        id=1, deadline=datetime(2024, 8, 16, tzinfo=UTC), finished=True,
        is_current=False, is_next=False,
    )
    assert gw.id == 1

    player = Player(
        id=1, web_name="P1", full_name="Player 1", team_id=1, team_short="T01",
        position="GK", price=50, status="a", chance_next=1.0,
    )
    assert player.position == "GK"

    squad = SquadState(
        team_id=1, next_gw=10, players=(OwnedPlayer(player_id=1, purchase_price=50, selling_price=50),),
        bank=5, free_transfers=1, chips_available=rules.CHIPS,
    )
    assert squad.ids == frozenset({1})
