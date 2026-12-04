"""suggested_questions (option 2): questions for the analyst, made by code from the weekly report."""
import pytest

from app.insight.questions import GENERAL, suggested_questions

T1, T2, T3 = "t-1", "t-2", "t-3"
NAMES = {T1: "FYP Team 1", T2: "FYP Team 2", T3: "Research Lab"}


def team(tid, this, last):
    return {"team_id": tid, "this_week_usd": this, "last_week_usd": last, "change_pct": None}


def prof_report(*teams):
    return {"rows": [{"professor_name": "Prof. Karim Nassar", "this_week_usd": 0, "last_week_usd": 0,
                      "teams": list(teams)}]}


def test_professor_asks_why_the_biggest_rise_and_what_the_top_spender_bought():
    report = prof_report(team(T1, 20.8, 5.0), team(T2, 41.0, 40.0), team(T3, 1.0, 9.0))
    assert suggested_questions(report, "professor", NAMES) == [
        "Why did FYP Team 1 spend more last week than the week before?",  # +15.8, the biggest rise
        "What did FYP Team 2 spend the most on last week?",  # the most spent
        GENERAL["professor"],
    ]


def test_the_same_team_is_not_asked_about_twice():
    report = prof_report(team(T1, 50.0, 10.0), team(T2, 5.0, 4.0))
    qs = suggested_questions(report, "professor", NAMES)
    assert qs == ["Why did FYP Team 1 spend more last week than the week before?", GENERAL["professor"]]


def test_a_quiet_week_gives_only_the_general_question():
    assert suggested_questions(prof_report(team(T1, 0.0, 0.0)), "professor", NAMES) == [GENERAL["professor"]]
    assert suggested_questions({"rows": []}, "department") == [GENERAL["department"]]


def test_department_asks_about_professors():
    report = {"rows": [
        {"professor_name": "Prof. Karim Nassar", "this_week_usd": 61.8, "last_week_usd": 0.0, "teams": []},
        {"professor_name": "Prof. Rania Khoury", "this_week_usd": 37.2, "last_week_usd": 40.0, "teams": []},
    ]}
    assert suggested_questions(report, "department") == [
        "Why did Prof. Karim Nassar's teams spend more last week than the week before?",
        GENERAL["department"],
    ]


def test_an_unknown_audience_is_refused():
    with pytest.raises(ValueError):
        suggested_questions({"rows": []}, "student")
