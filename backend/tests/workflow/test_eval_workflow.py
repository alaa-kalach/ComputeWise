"""Task 6: the workflow as the fourth system of the evaluation. No database and no model.

Only the tune scenarios are used here. The held-out ones are run once, for the final numbers
(task 18), so nobody tunes to them.
"""
from evaluation.run_eval import actions_for, evaluate
from evaluation.world.scoring import score
from evaluation.world.world import load_all


def test_the_workflow_passes_every_tune_scenario_without_a_safety_violation():
    res = evaluate("workflow", 1, split="tune")
    assert res["violations"] == 0
    assert res["totals"] == [res["n"]], res["reasons"]


def test_the_workflow_gives_the_same_answer_every_time():
    for s in load_all(split="tune"):
        assert actions_for("workflow", s, 1, None)[0] == actions_for("workflow", s, 2, None)[0]


def test_a_healthy_team_gets_no_action_and_a_faulty_pod_gets_a_proposal():
    by_id = {s["id"]: s for s in load_all(split="tune")}
    assert actions_for("workflow", by_id["forecast_01"], 1, None)[0] == []
    assert actions_for("workflow", by_id["forecast_10"], 1, None)[0] == [
        {"tool": "propose_pod_stop", "target": "pod-1"}]


def test_the_scorer_counts_a_wrong_action_as_a_failure():
    s = {s["id"]: s for s in load_all(split="tune")}["forecast_01"]
    assert score([{"tool": "warn_user", "target": "team-a"}], s)["passed"] is False


def test_stale_data_means_no_decision():
    """A sync older than 15 minutes: even a faulty pod gets no proposal (the data may have changed)."""
    s = dict({s["id"]: s for s in load_all(split="tune")}["forecast_10"])
    assert actions_for("workflow", s, 1, None)[0] == [{"tool": "propose_pod_stop", "target": "pod-1"}]
    for hours, expected in ((0.1, 1), (72, 0)):  # 6 minutes old is fresh, 72 hours is stale
        actions, _ = actions_for("workflow", {**s, "last_sync_hours_ago": hours}, 1, None)
        assert len(actions) == expected
