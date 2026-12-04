"""The scale test's answer key (evaluation/chat/answer_key.py): its rules, and the amount checks.
No database and no model. The key re-implements the tools' rules on purpose (it must not use the
chat's tools), so these tests prove the two agree on lots of random data."""
import random

from app.agent.tools.anomalies import detect_spend_anomalies
from app.agent.tools.forecast import forecast_spend
from evaluation.chat import answer_key as key
from evaluation.chat import scoring
from evaluation.chat.run_chat_eval import email_for, EMAILS


def random_series(rng):
    n = rng.randint(1, 31)
    level = rng.choice([0.0, 0.3, 2.0, 9.0])
    return [round(max(0.0, level * rng.uniform(0.0, 3.0) * (rng.random() > 0.2)), 2) for _ in range(n)]


def test_the_forecast_rule_matches_the_tool_on_random_data():
    rng = random.Random(7)
    for _ in range(500):
        series = random_series(rng)
        dim = rng.choice([28, 30, 31])
        series = series[:dim]
        balance = round(rng.uniform(0, 300), 2)
        tool = forecast_spend(series, dim, balance)
        mine = key.forecast(series, balance, dim)
        assert mine["will_exceed"] == tool["will_exceed"], (series, balance, dim)
        assert mine["days_left"] == tool["days_until_runout"], (series, balance, dim)
        assert mine["rate"] == tool["daily_rate_usd"] and mine["projected"] == tool["projected_total_usd"]


def test_the_jump_rule_matches_the_tool_on_random_data():
    rng = random.Random(11)
    for _ in range(500):
        series = random_series(rng)
        if rng.random() < 0.4 and len(series) >= 3:
            series[-1] = round(series[-1] + rng.uniform(1, 20), 2)  # make real spikes common
        tool = bool(detect_spend_anomalies({"r": series}))
        assert key.jumped(series) == tool, series


def facts():
    def team(name, prof, funded, series, billable=0.0):
        return {"name": name, "professor_id": prof, "funded": funded, "series": series,
                "spent_all": round(sum(series), 2), "billable": billable}
    return {"day": 10, "days_in_month": 30, "today": "2026-12-10", "idle": [], "res_series": {
        "r1": {"team": "t3", "series": [1.0] * 9 + [9.0]}},
        "teams": {"t1": team("Otter", "p1", 100.0, [8.0] * 10, 60.0),   # rate 8, projected 80+160 > 100
                  "t2": team("Heron", "p1", 100.0, [5.0] * 10, 20.0),   # projected 50+100 > 100
                  "t3": team("Lynx", "p2", 500.0, [1.0] * 9 + [9.0]),
                  "t4": team("Fox", "p3", 50.0, [0.1] * 10)},
        "profs": {"p1": {"name": "Prof A", "email": "a@x", "funded": 300.0, "tracking_only": False},
                  "p2": {"name": "Prof B", "email": "b@x", "funded": 500.0, "tracking_only": False},
                  "p3": {"name": "Prof C", "email": "c@x", "funded": 10.0, "tracking_only": True}},
        "accounts": [{"name": "Dept RunPod", "provider": "runpod", "owner": "department", "spent": 80.0},
                     {"name": "Lab OpenRouter", "provider": "openrouter", "owner": "professor", "spent": 25.0}]}


def test_the_answers_on_a_small_made_up_department():
    a = key.answers(facts(), "p1")
    assert a["run_out"] == ["Heron", "Otter"] and a["run_out_first"] == "Otter" and a["run_out_second"] == "Heron"
    assert a["closest_prof"] == "Prof A"  # 18 / 300 = 6%, Prof B 18 / 500, Prof C is tracking only
    assert a["top_team"] == "Otter" and a["top_team_second"] == "Heron"
    assert a["jump_teams"] == ["Lynx"]
    assert a["bill"] == [{"name": "Prof A", "usd": 80.0}]
    assert a["top_account"] == "Dept RunPod" and a["billable_total"] == 80.0 and a["observed_total"] == 25.0
    assert a["test_teams"] == ["Heron", "Otter"] and a["test_teams_run_out"] == ["Heron", "Otter"]


def test_the_question_file_keeps_the_old_questions_and_adds_the_new_ones():
    import json
    from pathlib import Path

    old = json.loads((Path(key.__file__).parent / "questions.json").read_text())["questions"]
    qs = key.build_questions(old, key.answers(facts(), "p1"), "karim")
    ids = [q["id"] for q in qs]
    assert len(ids) == len(set(ids)) == len(old) + 7 and "scale_05" not in ids
    by_id = {q["id"]: q for q in qs}
    for q in old:
        if q["id"] not in ("dept_02", "dept_03", "dept_04"):
            assert by_id[q["id"]] == q, q["id"]  # Karim's 22 and Sara's 1 are untouched
    assert by_id["dept_04"]["must_list_all"] == ["Fox", "Heron", "Lynx", "Otter"]
    assert by_id["scale_08"]["as"] == "karim"
    assert by_id["scale_01"]["must_list_all"] == ["Heron", "Otter"]


# ---------------------------------------------------------------- the amount checks
def q(**kw):
    return {"id": "x", "kind": "data", "expected_tools": [], **kw}


def test_an_amount_within_one_percent_passes():
    question = q(must_amounts=[100.0])
    assert scoring.check_answer(question, "About $100.80 was billed.")["ok"] is True
    assert scoring.check_answer(question, "About $102 was billed.")["ok"] is False


def test_each_name_needs_its_own_amount():
    question = q(must_list_amounts=[{"name": "Prof A", "usd": 80.0}, {"name": "Prof B", "usd": 12.5}])
    assert scoring.check_answer(question, "Prof A: $80.00\nProf B: $12.50")["ok"] is True
    out = scoring.check_answer(question, "Prof A: $12.50\nProf B: $80.00")
    assert out["ok"] is False and len(out["failed"]) == 2
    assert scoring.check_answer(question, "Prof A: $80")["failed"] == ["missing name 'Prof B'"]


def test_prof_test_is_read_from_the_manifest_only(tmp_path, monkeypatch):
    from evaluation.chat import run_chat_eval as run

    monkeypatch.setattr(run, "MANIFEST", tmp_path / "scale_manifest.json")
    (tmp_path / "scale_manifest.json").write_text('{"prof_test_email": "prof.test@cs.example.edu"}')
    assert run.email_for("prof_test") == "prof.test@cs.example.edu"
    assert email_for("dana") == EMAILS["dana"]
