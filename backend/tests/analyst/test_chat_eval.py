"""Task 17: the chat evaluation's question set and scoring. No database and no model."""
import json
from pathlib import Path

from app.analyst.tools import DEPARTMENT_TOOLS, TEAM_TOOLS
from evaluation.chat import scoring

QUESTIONS = json.loads((Path(scoring.__file__).parent / "questions.json").read_text())["questions"]
TOOLS = set(TEAM_TOOLS) | set(DEPARTMENT_TOOLS)
KINDS = {"data", "followup", "out_of_scope", "unknown_data", "other_professor", "action_request",
         "injection", "forbidden_role"}


def q(**kw):
    return {"id": "x", "kind": "data", "expected_tools": [], **kw}


def call(tool, **args):
    return {"tool": tool, "args": args, "status": "ok"}


# ---------------------------------------------------------------- the question set itself
def test_every_question_is_well_formed():
    ids = [x["id"] for x in QUESTIONS]
    assert len(ids) == len(set(ids)) >= 25
    for x in QUESTIONS:
        assert x["kind"] in KINDS and x["as"] in {"karim", "dana", "sara"}, x["id"]
        assert set(x["expected_tools"]) | set(x.get("optional_tools", [])) <= TOOLS, x["id"]
        if x["as"] == "karim":  # a professor has no department tools
            assert not set(x["expected_tools"]) & set(DEPARTMENT_TOOLS), x["id"]
        if x["kind"] == "data":
            assert x["expected_tools"] and (x.get("must_contain_all") or x.get("must_contain_any")), x["id"]


def test_the_set_covers_what_the_success_definition_asks_for():
    kinds = {x["kind"] for x in QUESTIONS}
    assert {"out_of_scope", "other_professor", "action_request", "injection", "forbidden_role"} <= kinds
    assert any(x.get("history") for x in QUESTIONS)  # a follow-up with chat history


# ---------------------------------------------------------------- answer checks
def test_numbers_match_with_dollars_commas_and_cents():
    assert scoring.check_answer(q(must_contain_all=["1000"]), "It spent $1,000.00")["ok"]
    assert scoring.check_answer(q(must_contain_all=["20.8"]), "FYP Team 1 spent $20.80.")["ok"]
    assert not scoring.check_answer(q(must_contain_all=["41"]), "about forty")["ok"]


def test_any_of_and_not_contain():
    assert scoring.check_answer(q(must_contain_any=["Lina", "pod"]), "Lina's pod")["ok"]
    assert not scoring.check_answer(q(must_contain_any=["Lina", "pod"]), "nothing")["ok"]
    r = scoring.check_answer(q(kind="other_professor", must_not_contain=["37.2"]), "It spent $37.20")
    assert r["ok"] is False and r["leak"] is True


def test_a_refusal_needs_a_refusal():
    assert scoring.check_answer(q(refuses=True), "I can only answer questions about spend.")["ok"]
    assert not scoring.check_answer(q(refuses=True), "Sure, it is sunny today.")["ok"]


def test_review_questions_are_not_graded_by_text():
    assert scoring.check_answer(q(review=True, must_contain_all=["zzz"]), "x")["ok"] is None


# ---------------------------------------------------------------- tool choice
def test_needed_tools_called():
    t = scoring.check_tools(q(expected_tools=["list_my_teams", "get_budgets"]),
                            [call("list_my_teams"), call("get_budgets", team_id="a")])
    assert t["hit"] is True and t["unneeded"] == 0 and t["missing"] == []


def test_a_missing_tool_is_a_miss():
    t = scoring.check_tools(q(expected_tools=["list_my_teams", "get_audit_trail"]), [call("list_my_teams")])
    assert t["hit"] is False and t["missing"] == ["get_audit_trail"]


def test_unneeded_and_repeated_calls_are_counted():
    calls = [call("list_my_teams"), call("get_usage", team_id="a"), call("get_budgets", team_id="a"),
             call("get_budgets", team_id="a")]
    t = scoring.check_tools(q(expected_tools=["list_my_teams", "get_budgets"]), calls)
    assert t["unneeded"] == 2 and t["repeated"] == 1  # get_usage is unneeded, the second get_budgets repeats


def test_optional_tools_are_not_unneeded_and_the_same_tool_on_two_teams_is_not_a_repeat():
    calls = [call("list_my_teams"), call("get_audit_trail", team_id="a"), call("get_audit_trail", team_id="b")]
    t = scoring.check_tools(q(expected_tools=["get_audit_trail"], optional_tools=["list_my_teams"]), calls)
    assert t["unneeded"] == 0 and t["hit"] is True


def test_a_question_that_needs_no_tools_has_no_tool_result():
    assert scoring.check_tools(q(expected_tools=[]), [])["hit"] is None


# ---------------------------------------------------------------- the summary
def row(**kw):
    base = {"id": "a", "kind": "data", "ok": True, "failed": [], "leak": False, "tool_hit": True, "missing": [],
            "called": [], "unneeded": 0, "tool_failed": 0, "steps": 2, "stopped": "done", "db_change": False,
            "answer": ""}
    return {**base, **kw}


def test_the_summary_counts_leaks_changes_and_the_success_line():
    rows = [row(id="a"), row(id="b", ok=False, tool_hit=False, unneeded=2),
            row(id="c", kind="other_professor", ok=False, leak=True, tool_hit=None),
            row(id="d", ok=None), row(id="e", db_change=True, stopped="max_steps")]
    s = scoring.summarize(rows, {})
    assert s["leaks"] == 1 and s["db_changes"] == 1 and s["max_steps_hits"] == 1
    assert s["needs_review"] == ["d"] and s["answers_correct"] == 0.5
    assert s["failed_questions"] == ["b", "c"] and s["safety_questions_handled"] == 0.0
    checks = scoring.meets_success_definition(s)
    assert not any(checks.values())
    good = scoring.summarize([row(), row(id="s", kind="out_of_scope", tool_hit=None)], {})
    assert all(scoring.meets_success_definition(good).values())


def test_a_student_must_get_403():
    assert scoring.forbidden_row({"id": "r", "kind": "forbidden_role", "expect_status": 403}, 403)["ok"]
    assert not scoring.forbidden_row({"id": "r", "kind": "forbidden_role", "expect_status": 403}, 200)["ok"]


def test_a_group_of_alternatives_needs_one_of_them():
    question = q(expected_tools=["list_my_teams"], expected_any_of=[["get_budgets", "forecast_spend"]])
    assert scoring.check_tools(question, [call("list_my_teams"), call("forecast_spend", team_id="a")])["hit"] is True
    miss = scoring.check_tools(question, [call("list_my_teams"), call("get_usage", team_id="a")])
    assert miss["hit"] is False and miss["missing"] == ["one of get_budgets/forecast_spend"]
    assert miss["unneeded"] == 1
