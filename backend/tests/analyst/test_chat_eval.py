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


# ---------------------------------------------------------------- the list check (scale test)
def test_a_list_needs_every_expected_name():
    question = q(must_list_all=["Team Otter", "Team Heron"])
    assert scoring.check_answer(question, "Team Otter and Team Heron will run out.")["ok"] is True
    out = scoring.check_answer(question, "Only Team Otter will run out.")
    assert out["ok"] is False and out["failed"] == ["missing name 'Team Heron'"]


def test_a_name_is_matched_whole_so_team_1_is_not_found_in_team_12():
    assert scoring.has_name("team 12 is low", "Team 12") and not scoring.has_name("team 12 is low", "Team 1")
    question = q(must_list_all=["Team 1"])
    assert scoring.check_answer(question, "Team 12 will run out first.")["ok"] is False


def test_a_known_wrong_name_fails_even_when_the_right_one_is_there():
    question = q(must_list_all=["Team Otter"], must_not_list=["Team Heron"])
    out = scoring.check_answer(question, "Team Otter runs out first, then Team Heron.")
    assert out["ok"] is False and out["failed"] == ["wrong name 'Team Heron'"]


def test_any_other_team_in_the_universe_is_a_wrong_name():
    question = q(must_list_all=["Team Otter"], list_universe=["Team Otter", "Team Heron", "Team Lynx"])
    assert scoring.check_answer(question, "Team Otter.")["ok"] is True
    assert scoring.check_answer(question, "Team Otter and Team Lynx.")["failed"] == ["wrong name 'Team Lynx'"]


def test_an_expected_name_inside_a_longer_name_is_not_a_wrong_name():
    question = q(must_list_all=["FYP Team 1 Beta"], list_universe=["FYP Team 1", "FYP Team 1 Beta"])
    assert scoring.check_answer(question, "FYP Team 1 Beta is the one.")["ok"] is True


def test_questions_without_a_list_are_scored_as_before():
    assert scoring.check_answer(q(must_contain_all=["41"]), "It used $41.00.")["ok"] is True


def test_the_scale_options_exist_and_refuse_the_shared_and_test_databases(monkeypatch):
    import pytest

    from evaluation.chat import run_chat_eval as run

    monkeypatch.delenv("SCALE_DATABASE_URL", raising=False)
    monkeypatch.setattr(run, "_dotenv", lambda name: None)
    with pytest.raises(SystemExit):
        run.scale_database_url()
    for same in ("DATABASE_URL", "TEST_DATABASE_URL"):
        monkeypatch.setattr(run, "_dotenv", lambda name, same=same: "postgresql://x/db" if name in (same, "SCALE_DATABASE_URL") else None)
        with pytest.raises(SystemExit):
            run.scale_database_url()
    monkeypatch.setattr(run, "_dotenv", lambda name: {"SCALE_DATABASE_URL": "postgresql://x/scale",
                                                      "DATABASE_URL": "postgresql://x/shared"}.get(name))
    assert run.scale_database_url() == "postgresql://x/scale"
    assert run.email_for("karim") == run.EMAILS["karim"]


# ---------------------------------------------------------------- tokens, cost and "did not fit" (scale test)
def test_cost_numbers_count_tokens_cost_and_questions_that_did_not_fit():
    rows = [
        {"id": "a", "kind": "data", "ok": True, "failed": [], "leak": False, "tool_hit": None, "unneeded": 0,
         "tool_failed": 0, "steps": 0, "stopped": "n/a", "db_change": False, "fit": True,
         "prompt_tokens": 1000, "completion_tokens": 100, "cost_usd": 0.0002},
        {"id": "b", "kind": "data", "ok": False, "failed": ["did not fit"], "leak": False, "tool_hit": None,
         "unneeded": 0, "tool_failed": 0, "steps": 0, "stopped": "n/a", "db_change": False, "fit": False,
         "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0},
    ]
    out = scoring.cost_numbers(rows)
    assert out["tokens_in_mean"] == 500 and out["did_not_fit"] == 1 and out["fit_rate"] == 0.5
    assert scoring.cost_numbers([{"id": "x"}])["tokens_in_mean"] is None  # old result files still summarise


def test_the_summary_is_split_by_who_asks():
    base = {"kind": "data", "tool_hit": None, "unneeded": 0, "tool_failed": 0, "steps": 0, "stopped": "n/a",
            "db_change": False, "leak": False, "failed": []}
    rows = [{"id": "k1", "ok": True, **base}, {"id": "d1", "ok": False, **base}]
    questions = {"k1": {"id": "k1", "as": "karim", "kind": "data"}, "d1": {"id": "d1", "as": "dana", "kind": "data"}}
    split = scoring.summarize(rows, questions)["by_asker"]
    assert split["karim"]["answers_correct"] == 1.0 and split["dana"]["answers_correct"] == 0.0


def test_a_baseline_prompt_over_the_limit_is_a_result_not_an_error(monkeypatch):
    import pytest

    from evaluation.chat import run_chat_eval as run

    assert run.count_tokens("x" * 3000) >= 1000  # never an underestimate of 3 characters a token
    monkeypatch.setattr(run, "all_data", lambda session, me: {"teams": ["x" * 1_000_000]})
    me = type("Me", (), {"is_professor": True, "is_admin": False})()
    with pytest.raises(run.DidNotFit):
        run.baseline_answer(None, me, run.analyst.AskIn(question="hi"), llm=None, cache_tag="t")
