# player lock tests, need TEST_DATABASE_URL like the db tests in test_processInput.py

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from draft import NoPickError, OverBudgetError, PickAlreadyMadeError, PlayerAlreadyLockedError, PlayerNotFoundError, \
    is_locked, lock_player, seat_pick, na, set_up_draft, new_draft, current_pick, make_pick, undo, continue_turn, \
    get_draft_data, trade_players, TradeError
from processInput import process_file
from group import load_group_data

TEST_DB = os.environ.get("TEST_DATABASE_URL")
# This will stop the test for things that don't need the DB up from running
#pytestmark = pytest.mark.skipif(not TEST_DB, reason="set TEST_DATABASE_URL to run database tests")


@pytest.fixture
def db(monkeypatch, tmp_path):
    import psycopg
    monkeypatch.setenv("DATABASE_URL", TEST_DB)
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        # drop the draft tables too, so every test starts from a clean database
        conn.execute("DROP TABLE IF EXISTS trades, picks, current_state, groups, stats, players CASCADE")
        players = tmp_path / "players.csv"
        players.write_text("ID,Player,Salary\n1,First Guy,100\n2,Second Guy,200\n3,Third Guy,300\n")
        assert process_file(players)["ok"]
        yield conn


def test_new_players_start_unlocked(db):
    assert is_locked(db, 1) is False


def test_lock_player_locks_them(db):
    lock_player(db, 1)
    assert is_locked(db, 1) is True


def test_locking_one_player_leaves_the_others_alone(db):
    lock_player(db, 1)
    assert is_locked(db, 2) is False and is_locked(db, 3) is False



def test_cannot_lock_a_player_twice(db):
    lock_player(db, 2)
    with pytest.raises(PlayerAlreadyLockedError):
        lock_player(db, 2)
    assert is_locked(db, 2) is True


def test_two_teams_picking_at_the_same_time_only_one_gets_him(db):
    # A locks player 1 but hasn't committed, B tries the same player and should lose
    import threading
    import psycopg

    team_b_result = []

    def team_b_picks():
        with psycopg.connect(TEST_DB) as conn_b:
            try:
                lock_player(conn_b, 1)
                team_b_result.append("got him")
            except PlayerAlreadyLockedError:
                team_b_result.append("already taken")

    with psycopg.connect(TEST_DB) as conn_a:
        lock_player(conn_a, 1)
        team_b = threading.Thread(target=team_b_picks)
        team_b.start()
        team_b.join(timeout=1)
        assert team_b.is_alive()  # still waiting on A
        conn_a.commit()
    team_b.join(timeout=5)

    assert team_b_result == ["already taken"]


def test_locking_an_unknown_id_is_an_error(db):
    with pytest.raises(PlayerNotFoundError):
        lock_player(db, 999)
    with pytest.raises(PlayerNotFoundError):
        is_locked(db, 999)


def test_first_pick_seat():
    assert seat_pick(1,3) == (1,1)

def test_last_pick_seat():
    assert seat_pick(3, 3) == (3, 1)

def test_middle_pick_seat():
    assert seat_pick(3, 5) == (3, 1)

def test_new_round_pick_seat():
    assert seat_pick(4,3) == (3,2)
    assert seat_pick(5, 3) == (2, 2)
    assert seat_pick(6, 3) == (1, 2)

def test_invalid_groups_pick_seat():
    assert seat_pick(4,0) == (-1,-1)
    assert seat_pick(4, 6) == (-1, -1)
    assert seat_pick(4, -10) == (-1, -1)
    assert seat_pick(4, 60) == (-1, -1)

def test_invalid_turns_pick_seat():
    assert seat_pick(-4,4) == (-1,-1)
    assert seat_pick(0, 3) == (-1, -1)

def test_na():
    assert na("") == 'N/A'
    assert na(None) == 'N/A'
    assert na("Hello") == 'Hello'

def test_set_up_draft(db):
    set_up_draft(db)
    assert db.execute("SELECT COUNT(*) FROM groups").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM picks").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM current_state").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 0

def test_start_new_draft(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    assert db.execute("SELECT COUNT(*) FROM groups").fetchone()[0] == 3
    assert db.execute("SELECT current_pick FROM current_state").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM picks").fetchone()[0] == 0

def test_current_pick(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    turn = current_pick(db)
    assert turn["pick_number"] == 1
    assert turn["round"] == 1
    assert turn["group"] == 1

def test_continue_no_pick(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    with pytest.raises(NoPickError):
        continue_turn(db)
    assert db.execute("SELECT current_pick FROM current_state").fetchone()[0] == 1

def test_continue_turn_test(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    make_pick(db, 1)
    assert continue_turn(db) == True
    assert db.execute("SELECT current_pick FROM current_state").fetchone()[0] == 2

def test_continue_turn_double_continue(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    make_pick(db, 1)
    assert continue_turn(db) == True
    with pytest.raises(NoPickError):
        continue_turn(db)
    assert db.execute("SELECT current_pick FROM current_state").fetchone()[0] == 2

def test_group(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    first_group = db.execute("SELECT id FROM groups WHERE seat =1").fetchone()[0]
    group = load_group_data(db, first_group)
    assert group.remaining == 1000000

def test_group_salary_down(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    first_group = db.execute("SELECT id FROM groups WHERE seat =1").fetchone()[0]
    db.execute("INSERT INTO picks VALUES (1,1,%s,1)", (first_group,),)
    group = load_group_data(db, first_group)
    assert group.remaining == 1000000-100

def test_cannot_undo_start(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    assert undo(db) == False

def test_verify_undo(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    make_pick(db, 1)
    continue_turn(db)
    assert undo(db) == True
    assert db.execute("SELECT COUNT(*) FROM picks").fetchone()[0] == 0
    assert db.execute("SELECT selected FROM players WHERE id = 1").fetchone()[0] == False
    assert db.execute("SELECT current_pick FROM current_state").fetchone()[0] == 1
    groups = load_group_data(db, 1)
    assert groups.remaining == 1000000

def test_undo_player_reselectable(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    make_pick(db, 1)
    continue_turn(db)
    undo(db)
    make_pick(db, 1)
    assert db.execute("SELECT COUNT(*) FROM picks").fetchone()[0] == 1

def test_multi_undo(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    make_pick(db, 1)
    continue_turn(db)
    make_pick(db, 2)
    continue_turn(db)
    undo(db)
    undo(db)
    assert db.execute("SELECT COUNT(*) FROM picks").fetchone()[0] == 0
    assert db.execute("SELECT current_pick FROM current_state").fetchone()[0] == 1

def test_make_pick_test(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    make_pick(db, 1)
    group, round = db.execute("SELECT group_id, round FROM picks WHERE player_id =1").fetchone()
    assert round == 1
    assert group == 1
    assert db.execute("SELECT selected FROM players WHERE id = 1").fetchone()[0] == True

def test_make_pick_only_one(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    assert make_pick(db, 1)["pick_number"] == 1
    with pytest.raises(PickAlreadyMadeError):
        make_pick(db, 2)

def test_make_pick_over_fail(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 10)
    with pytest.raises(OverBudgetError):
        make_pick(db,1)
    assert db.execute("SELECT COUNT(*) FROM picks").fetchone()[0] == 0

def test_get_draft_data_default(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 10)
    data = get_draft_data(db)
    assert data["picks"] == []
    groups = [g["name"] for g in data["groups"]]
    assert groups == ["Jean Grey", "Archie Grey", "Gris"]
    money = [g["money_left"] for g in data["groups"]]
    assert money == [10,10,10]
    assert data["trades"] == []

def test_turn_updates_draft_data(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 1000000)
    make_pick(db, 1)
    data = get_draft_data(db)
    pick = data["picks"][0]
    assert pick["round"] == 1
    assert pick["seat"] == 1
    assert pick["name"] == "First Guy"
    assert pick["player_id"] == 1
    assert pick["slot_seat"] == 1

def test_draft_data_final(db):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], 10)
    db.execute("UPDATE current_state SET current_pick = 31")
    data = get_draft_data(db)
    assert data["seat"] is None

# round 1 with 3 teams: team 1 drafts player 1 ($100), team 2 drafts player 2 ($200)
def draft_two_players(db, cap=250):
    set_up_draft(db)
    new_draft(db, ["Jean Grey", "Archie Grey", "Gris"], cap)
    make_pick(db, 1)
    continue_turn(db)
    make_pick(db, 2)
    continue_turn(db)


def test_trade_swaps_the_players(db):
    draft_two_players(db)
    trade_players(db, 1, 2)
    assert db.execute("SELECT group_id, player_id FROM picks ORDER BY pick_number").fetchall() == [(1, 2), (2, 1)]
    assert load_group_data(db, 1).remaining == 50
    assert load_group_data(db, 2).remaining == 150
    assert db.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 1


def test_trade_keeps_the_turn_order(db):
    draft_two_players(db)
    trade_players(db, 1, 2)
    assert current_pick(db)["group"] == 3


def test_trade_needs_two_drafted_players_on_different_teams(db):
    draft_two_players(db)
    with pytest.raises(TradeError):
        trade_players(db, 1, 3)
    with pytest.raises(TradeError):
        trade_players(db, 1, 1)


def test_trade_over_the_cap_fails(db):
    draft_two_players(db, cap=200)
    db.execute("UPDATE groups SET salary_cap = 150 WHERE id = 1")
    with pytest.raises(TradeError):
        trade_players(db, 1, 2)


def test_traded_pick_cant_be_undone(db):
    draft_two_players(db)
    trade_players(db, 1, 2)
    with pytest.raises(TradeError):
        undo(db)
    assert db.execute("SELECT COUNT(*) FROM picks").fetchone()[0] == 2