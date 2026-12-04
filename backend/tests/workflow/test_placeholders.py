"""Placeholders (v2 of tasks 4 and 7): the model writes {path}, code writes the number."""
import pytest

from app.workflow.placeholders import check_raw, fill, fmt, placeholder_list

FACTS = {
    "team_name": "FYP Team 2",
    "forecast": {"spent_usd": 1234.5, "days_until_runout": 4.2, "pct_used": 0.642, "will_exceed": True},
    "teams": [{"name": "Lab A", "change_pct": -13.1}, {"name": "Lab B", "change_pct": 5.0}],
    "week": {"from": "2026-11-23"},
}


@pytest.mark.parametrize("path, value, shown", [
    ("forecast.spent_usd", 1234.5, "$1,234.50"),
    ("forecast.days_until_runout", 4.2, "4.2"),
    ("forecast.pct_used", 0.642, "64%"),
    ("teams[0].change_pct", -13.1, "13.1%"),
    ("team_name", "FYP Team 2", "FYP Team 2"),
    ("forecast.will_exceed", True, None),
])
def test_code_formats_each_kind_of_value(path, value, shown):
    assert fmt(path, value) == shown


def test_a_good_text_passes_and_is_filled():
    raw = "{team_name} has spent {forecast.spent_usd} and runs out in {forecast.days_until_runout} days."
    assert check_raw(FACTS, raw) == []
    assert fill(FACTS, raw) == "FYP Team 2 has spent $1,234.50 and runs out in 4.2 days."


def test_a_name_with_digits_copied_from_the_facts_is_fine():
    assert check_raw(FACTS, "FYP Team 2 spent {forecast.spent_usd} since {week.from}.") == []


@pytest.mark.parametrize("raw, problem", [
    ("It spent $1,234.50.", "digit in the text: 1,234.50"),
    ("It runs out in 4 days.", "digit in the text: 4"),
    ("It spent {forecast.money}.", "unknown placeholder: {forecast.money}"),
    ("It spent {teams[5].name}.", "unknown placeholder: {teams[5].name}"),
    ("It is {forecast.will_exceed}.", "placeholder with no value: {forecast.will_exceed}"),
    ("Two teams spent more.", "number in words: Two"),
    ("Spending doubled.", "number in words: doubled"),
    ("{teams[0].name} rose by {teams[0].change_pct}.", "wrong direction: {teams[0].change_pct} is a drop"),
    ("{teams[1].name} fell {teams[1].change_pct}.", "wrong direction: {teams[1].change_pct} is a rise"),
])
def test_what_the_model_may_not_write(raw, problem):
    assert problem in check_raw(FACTS, raw)


def test_the_nearest_direction_word_counts():
    raw = "{teams[1].name} went up {teams[1].change_pct}, while {teams[0].name} fell {teams[0].change_pct}."
    assert check_raw(FACTS, raw) == []


def test_a_dollar_or_percent_sign_added_by_the_model_is_not_doubled():
    assert fill(FACTS, "${forecast.spent_usd}, {forecast.pct_used}%") == "$1,234.50, 64%"


def test_the_list_shows_every_usable_placeholder_and_its_value():
    lines = placeholder_list(FACTS).splitlines()
    assert "{forecast.spent_usd} = $1,234.50" in lines and "{teams[0].change_pct} = 13.1%" in lines
    assert not any("will_exceed" in line for line in lines)
