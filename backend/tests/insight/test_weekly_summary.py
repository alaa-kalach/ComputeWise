"""The weekly summary (task 7) with a fake model: the facts it gets, the number check, and no
summary whenever something is wrong. No database, no real model."""
import pytest

from app.insight.weekly_summary import build_facts, check_summary, summarize

PROF_A, PROF_B = "6b217482-d3fb-5a07-a4e2-b4c5622f3580", "0b41854d-7490-5224-9c58-4da8808c6cdf"
FYP1, LAB = "11111111-1111-4111-8111-111111111111", "33333333-3333-4333-8333-333333333333"
TEAMS = {FYP1: "FYP Team 1", LAB: "Research Lab"}

REPORT = {
    "week_start": "2026-11-09",
    "rows": [
        {"professor_id": PROF_A, "professor_name": "Karim Haddad", "this_week_usd": 42.5, "last_week_usd": 30.0,
         "change_pct": 41.7, "billable_usd": 40.0, "observed_usd": 2.5,
         "teams": [{"team_id": FYP1, "this_week_usd": 42.5, "last_week_usd": 30.0, "change_pct": 41.7},
                   {"team_id": LAB, "this_week_usd": 0.0, "last_week_usd": 0.0, "change_pct": None}]},
        {"professor_id": PROF_B, "professor_name": "Rania Khoury", "this_week_usd": 10.0, "last_week_usd": 20.0,
         "change_pct": -50.0, "billable_usd": 10.0, "observed_usd": 0.0,
         "teams": [{"team_id": LAB, "this_week_usd": 10.0, "last_week_usd": 20.0, "change_pct": -50.0}]},
    ],
    "totals": {"this_week_usd": 52.5, "last_week_usd": 50.0, "change_pct": 5.0},
    "escalations": {"pending": 2, "approved": 1, "rejected": 0, "failed": 0},
}
GOOD = ("Spending reached $52.50 last week, up 5.0% from $50.00. Karim Haddad spent the most at $42.50, "
        "up 41.7%, while Rania Khoury fell 50.0% to $10.00.")
# What the model writes (v2): placeholders, never a number. Filled in, it is exactly GOOD.
GOOD_RAW = ("Spending reached {total.this_week_usd} last week, up {total.change_pct} from {total.week_before_usd}. "
            "{professors[0].name} spent the most at {professors[0].this_week_usd}, up {professors[0].change_pct}, "
            "while {professors[1].name} fell {professors[1].change_pct} to {professors[1].this_week_usd}.")


class FakeLLM:
    def __init__(self, content=None, error=None):
        self.content, self.error, self.calls = content, error, []

    def chat(self, messages, tools=None, cache_tag=""):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return {"content": self.content, "tool_calls": [], "usage": {"total_tokens": 120}}


# ---------------------------------------------------------------- the facts
def test_the_department_gets_names_never_ids():
    facts = build_facts(REPORT, "department", TEAMS)
    assert [p["name"] for p in facts["professors"]] == ["Karim Haddad", "Rania Khoury"]
    assert facts["professors"][0]["teams"] == [  # a team with no spend either week is left out
        {"spend_rank": 1, "name": "FYP Team 1", "this_week_usd": 42.5, "week_before_usd": 30.0, "change_pct": 41.7}]
    assert facts["week"] == {"from": "2026-11-09", "to": "2026-11-15"}
    assert "proposals_this_week" not in facts and "pending" not in str(facts)  # spending only
    text = str(facts)
    assert PROF_A not in text and FYP1 not in text


def test_the_professor_gets_only_his_teams():
    mine = {**REPORT, "rows": REPORT["rows"][:1],
            "totals": {"this_week_usd": 42.5, "last_week_usd": 30.0, "change_pct": 41.7}}
    facts = build_facts(mine, "professor", TEAMS)
    assert "professors" not in facts and [t["name"] for t in facts["teams"]] == ["FYP Team 1"]
    assert "Rania" not in str(facts)


def test_an_unknown_audience_is_refused():
    with pytest.raises(ValueError):
        build_facts(REPORT, "student", TEAMS)


# ---------------------------------------------------------------- the check
def test_a_summary_with_only_the_facts_passes():
    assert check_summary(build_facts(REPORT, "department", TEAMS), GOOD) == []


@pytest.mark.parametrize("bad, problem", [
    (GOOD.replace("$52.50", "$52.00"), "number not in the facts: 52.00"),
    (GOOD + " Karim spent $32.50 more than Rania.", "number not in the facts: 32.50"),  # its own arithmetic
    (GOOD.replace("41.7%", "42%"), "number not in the facts: 42"),  # rounded
    (GOOD + f" See {FYP1}.", f"id in the text: {FYP1}"),
])
def test_a_wrong_number_or_an_id_fails(bad, problem):
    assert problem in check_summary(build_facts(REPORT, "department", TEAMS), bad)


def test_code_ranks_the_spenders_and_names_the_biggest_changes():
    report = {**REPORT, "rows": list(reversed(REPORT["rows"]))}  # lowest spender first
    facts = build_facts(report, "department", TEAMS)
    assert [p["name"] for p in facts["professors"]] == ["Karim Haddad", "Rania Khoury"]
    assert [p["spend_rank"] for p in facts["professors"]] == [1, 2]
    assert facts["most_increased"] == {"name": "Karim Haddad", "change_pct": 41.7}
    assert facts["most_decreased"] == {"name": "Rania Khoury", "change_pct": -50.0}


def test_a_drop_written_without_its_minus_sign_passes():
    facts = {"total": {"this_week_usd": 10.0, "week_before_usd": 12.0, "change_pct": -16.7}}
    assert check_summary(facts, "Spending fell by 16.7% to $10.00, from $12.00 the week before.") == []


def test_a_long_text_fails():
    assert any(p.startswith("too long") for p in check_summary(build_facts(REPORT, "department", TEAMS), GOOD * 6))


# ---------------------------------------------------------------- summarize
def test_a_good_summary_is_used():
    llm = FakeLLM(GOOD_RAW)
    result = summarize(REPORT, "department", TEAMS, llm=llm)
    assert result.text == GOOD and result.source == "llm" and result.why is None and result.tokens == 120
    assert result.raw == GOOD_RAW
    prompt = llm.calls[0][1]["content"]
    assert "department admin" in prompt and "Karim Haddad" in prompt and PROF_A not in prompt
    assert "{professors[1].change_pct} = 50.0%" in prompt  # the placeholders, with what they show
    assert "never mention proposals" in llm.calls[0][0]["content"]


@pytest.mark.parametrize("llm, why", [
    (FakeLLM(GOOD), "placeholder_check"),  # v2: a number written by the model itself
    (FakeLLM(GOOD_RAW.replace("{professors[1].this_week_usd}", "{professors[1].spent}")), "placeholder_check"),
    (FakeLLM(GOOD_RAW.replace("fell {professors[1]", "rose {professors[1]")), "placeholder_check"),
    (FakeLLM(GOOD_RAW + " Two professors spent money."), "placeholder_check"),
    (FakeLLM(GOOD_RAW * 6), "format_check"),
    (FakeLLM(""), "empty"),
    (FakeLLM(None), "empty"),
    (FakeLLM(error=TimeoutError()), "llm_error: TimeoutError"),
])
def test_anything_wrong_means_no_summary(llm, why):
    result = summarize(REPORT, "department", TEAMS, llm=llm)
    assert result.text is None and result.source == "none" and result.why == why


def test_a_week_with_no_spend_asks_nothing():
    empty = {**REPORT, "rows": [], "totals": {"this_week_usd": 0.0, "last_week_usd": 0.0, "change_pct": None}}
    llm = FakeLLM(GOOD_RAW)
    result = summarize(empty, "department", TEAMS, llm=llm)
    assert result.text is None and result.why == "no spend" and llm.calls == []
