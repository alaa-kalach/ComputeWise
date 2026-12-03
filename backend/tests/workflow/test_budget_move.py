"""The budget-move rule. The rule itself needs no database; the last test reads the seed."""
from datetime import datetime, timezone
from decimal import Decimal as D

from app.workflow.budget_move import (MIN_MOVE_USD, TeamPosition, budget_move_for, choose_budget_move,
                                      team_positions)
from tests.conftest import seed_id


def team(name, balance, spent, projected):
    return TeamPosition(f"id-{name}", name, D(str(balance)), D(str(spent)), D(str(projected)))


def test_no_team_is_short_so_no_move():
    assert choose_budget_move([team("A", 50, 10, 30), team("B", 50, 10, 40)]) is None


def test_the_giver_with_the_most_money_left_gives_the_shortfall():
    short = team("Short", 50, 41, 65)  # 15 short
    rich = team("Rich", 100, 20, 40)  # 60 spare, 80 left
    poor = team("Poor", 100, 60, 80)  # 20 spare, 40 left
    move = choose_budget_move([short, poor, rich])
    assert (move.from_team_id, move.to_team_id, move.amount_usd) == ("id-Rich", "id-Short", D("15.00"))
    assert move.covers_shortfall is True


def test_the_amount_is_capped_at_what_the_giver_will_not_need():
    short = team("Short", 50, 41, 90)  # 40 short
    giver = team("Giver", 100, 20, 80)  # 20 spare, minus the 10% margin ($10) = 10 to give, though 80 left
    move = choose_budget_move([short, giver])
    assert move.amount_usd == D("10.00")
    assert move.covers_shortfall is False


def test_a_giver_keeps_a_safety_margin_so_it_is_never_drained_to_its_forecast():
    giver = team("Giver", 50, 20, 48)  # will use 48 of 50: only $2 spare, and the margin is $5
    assert giver.spare_usd == D("0")
    assert choose_budget_move([team("Short", 50, 41, 65), giver]) is None


def test_a_team_that_will_run_out_itself_never_gives():
    assert choose_budget_move([team("A", 50, 41, 65), team("B", 50, 40, 60)]) is None


def test_the_biggest_shortfall_is_served_first_and_the_next_is_tried_if_nobody_can_give():
    big = team("Big", 50, 45, 100)  # 50 short
    small = team("Small", 50, 45, 60)  # 10 short
    giver = team("Giver", 100, 10, 50)  # 50 spare
    assert choose_budget_move([small, big, giver]).to_team_id == "id-Big"
    # the only giver is also short, so nobody can help
    assert choose_budget_move([small, big]) is None


def test_tiny_moves_are_not_proposed():
    short = team("Short", 50, 41, 50.50)  # 0.50 short
    assert D("0.50") < MIN_MOVE_USD
    assert choose_budget_move([short, team("Giver", 100, 10, 30)]) is None


def test_a_tie_goes_to_the_lower_name_so_the_answer_never_changes():
    short = team("Short", 50, 41, 60)
    a, b = team("A", 100, 20, 40), team("B", 100, 20, 40)
    assert choose_budget_move([short, b, a]).from_team_id == "id-A"
    assert choose_budget_move([short, a, b]).from_team_id == "id-A"


def test_the_payload_matches_a_budget_change_proposal():
    move = choose_budget_move([team("Short", 50, 41, 60), team("Giver", 100, 20, 40)])
    assert move.payload() == {"from_team_id": "id-Giver", "to_team_id": "id-Short", "amount_usd": "10.00"}


# ---- on the seeded database (Karim's two teams: FYP Team 2 spent $41 of $50, FYP Team 1 spent $20.80 of $100)
NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


def test_on_the_seed_fyp_team_1_gives_to_fyp_team_2(session):
    prof = seed_id("prof_a")
    positions = {p.name: p for p in team_positions(session, prof, now=NOW)}
    assert positions["FYP Team 2"].shortfall_usd > 0
    move = budget_move_for(session, prof, now=NOW)
    assert move is not None
    assert (move.from_team_id, move.to_team_id) == (str(seed_id("fyp1")), str(seed_id("fyp2")))
    assert 0 < move.amount_usd <= positions["FYP Team 1"].remaining_usd
    assert move.amount_usd <= positions["FYP Team 1"].spare_usd
