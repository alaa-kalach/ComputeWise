"""The team review workflow. The rules and the text need no database; the last tests read the seed."""
from datetime import datetime, timezone
from decimal import Decimal as D

import pytest

import app.adapters as adapters_pkg
from app.adapters.mock import WORLD
from app.agent.gates import reason_missing
from app.models import Escalation, Notification
from app.workflow import templates
from app.workflow.budget_move import BudgetMove, TeamPosition
from app.workflow.team_review import TeamFacts, decide_team, review_team
from sqlmodel import select
from tests.conftest import seed_id

TEAM = "team-1"


def forecast(balance=100.0, spent=20.0, projected=60.0, days_left=20, runout=None):
    return {"status": "ok", "balance_usd": balance, "spent_usd": spent, "projected_total_usd": projected,
            "days_left": days_left, "will_exceed": projected > balance, "days_until_runout": runout}


def usage(*rows):
    top = [{"label": r["label"], "last_7_days_usd": r["last_7_days_usd"], "spent_usd": r["spent_usd"]}
           for r in rows][:3]
    return {"status": "ok", "resources": list(rows), "top_drivers": top}


def key_row(rid="key-1", status="active", last7=14.0):
    return {"id": rid, "type": "key", "label": "Sara's key demo", "status": status,
            "spent_usd": 20.0, "last_7_days_usd": last7}


def pod_row(rid="pod-1", last7=7.0):
    return {"id": rid, "type": "pod", "label": "Omar's RTX A4000 pod", "status": "running",
            "spent_usd": 12.0, "last_7_days_usd": last7}


def idle_pod(rid="pod-1", hourly=1.0):
    return {"id": rid, "user": "Omar", "gpu_type": "RTX A4000", "hourly_usd": hourly, "idle_hours": 30.0,
            "idle_cost_usd": 30.0}


def jump(rid="key-1"):
    return {"resource_id": rid, "latest_usd": 9.0, "baseline_usd": 1.0, "ratio": 9.0}


def facts(**kw):
    base = dict(team_id=TEAM, team_name="FYP Team 2", forecast=forecast(), usage=usage(key_row(), pod_row()))
    base.update(kw)
    return TeamFacts(**base)


def sibling_move(covers=True):
    giver = TeamPosition("team-2", "FYP Team 1", D("100"), D("20"), D("40"))
    move = BudgetMove("team-2", TEAM, D("15.00"), covers)
    return {"move": move, "positions": {"team-2": giver}}


def kinds(actions):
    return [a.kind for a in actions]


# ---------------------------------------------------------------- the rules
def test_a_healthy_team_gets_nothing():
    assert decide_team(facts()) == []


def test_an_idle_pod_is_proposed_for_stopping():
    out = decide_team(facts(idle_pods=[idle_pod()]))
    assert kinds(out) == ["propose_pod_stop"] and out[0].target == "pod-1"


def test_a_key_whose_spend_jumped_is_proposed_for_disabling():
    out = decide_team(facts(anomalies=[jump()]))
    assert kinds(out) == ["propose_key_disable"] and out[0].target == "key-1"


def test_a_jump_on_a_pod_or_a_dead_key_is_not_a_key_proposal():
    pod_jump = facts(anomalies=[jump("pod-1")])
    dead = facts(usage=usage(key_row(status="disabled")), anomalies=[jump()])
    unknown = facts(anomalies=[jump("nobody")])
    assert decide_team(pod_jump) == decide_team(dead) == decide_team(unknown) == []


def test_a_team_can_get_more_than_one_action():
    out = decide_team(facts(idle_pods=[idle_pod()], anomalies=[jump()]))
    assert kinds(out) == ["propose_pod_stop", "propose_key_disable"]


def test_a_forecast_overrun_with_no_spare_money_warns_the_team():
    f = facts(forecast=forecast(balance=50, spent=41, projected=65, runout=4.0))
    assert kinds(decide_team(f)) == ["warn_user"]


def test_a_forecast_overrun_with_a_sibling_that_can_give_proposes_the_move_and_warns():
    f = facts(forecast=forecast(balance=50, spent=41, projected=65), **sibling_move())
    out = decide_team(f)
    assert kinds(out) == ["propose_budget_change", "warn_user"] and out[0].amount_usd == "15.00"


def test_the_team_is_warned_whether_or_not_the_move_covers_the_shortfall():
    full = facts(forecast=forecast(balance=50, spent=41, projected=65), **sibling_move(covers=True))
    part = facts(forecast=forecast(balance=50, spent=41, projected=90), **sibling_move(covers=False))
    assert kinds(decide_team(full)) == kinds(decide_team(part)) == ["propose_budget_change", "warn_user"]


def test_stopping_the_faulty_pod_may_fix_the_forecast_so_no_warning():
    # 20 days left x 24 h x $1 an hour = $480 saved, far more than the $15 shortfall
    f = facts(forecast=forecast(balance=50, spent=41, projected=65), idle_pods=[idle_pod()])
    assert kinds(decide_team(f)) == ["propose_pod_stop"]


def test_a_small_faulty_thing_does_not_fix_a_big_overrun():
    f = facts(forecast=forecast(balance=50, spent=41, projected=200), idle_pods=[idle_pod(hourly=0.01)])
    assert kinds(decide_team(f)) == ["propose_pod_stop", "warn_user"]


def test_no_warning_when_the_last_three_days_cost_nothing():
    """A burst of work that has ended: the 7-day rate still projects an overrun, but nothing was
    spent in the last 3 days, so there is nothing to warn about."""
    f = {**forecast(projected=150.0), "days_elapsed": 14, "last_3_days_usd": 0.0}
    assert decide_team(facts(forecast=f)) == []
    f["last_3_days_usd"] = 4.0  # still spending: the warning stays
    assert kinds(decide_team(facts(forecast=f))) == ["warn_user"]


def test_a_slow_climb_on_a_key_is_proposed_for_disabling():
    climb = {"resource_id": "key-1", "kind": "climb", "latest_usd": 2.45, "baseline_usd": 0.66,
             "ratio": 3.7, "rising_days": 5}
    actions = decide_team(facts(anomalies=[climb]))
    assert kinds(actions) == ["propose_key_disable"]
    text = templates.write("propose_key_disable", actions[0].facts)
    assert "every day for 5 days" in text and reason_missing(text) == []


def test_spending_that_just_sped_up_is_caught_by_the_3_day_rate():
    """Error analysis (task 19), blind_04: a busy pod started 2 days ago. The 7-day rate ($4.98 a
    day) projects $88 of $100, so the team looked fine; at the last 3 days' rate ($11.29) the $61.88
    left runs out in about 5.5 days, before the month ends. The workflow now warns a day earlier."""
    f = {"status": "ok", "balance_usd": 100.0, "spent_usd": 38.12, "days_elapsed": 20, "days_left": 10,
         "daily_rate_usd": 4.98, "projected_total_usd": 87.92, "will_exceed": False,
         "days_until_runout": None, "last_3_days_usd": 33.87}
    actions = decide_team(facts(forecast=f))
    assert kinds(actions) == ["warn_user"]
    used = actions[0].facts["forecast"]
    assert used["rate_window_days"] == 3 and used["daily_rate_usd"] == 11.29
    assert used["projected_total_usd"] == 151.02 and used["days_until_runout"] == 5.5
    from app.workflow.writer import check_text
    assert check_text("warn_user", actions[0].facts, templates.write("warn_user", actions[0].facts)) == []


def test_the_3_day_rate_never_lowers_the_forecast():
    """Slower recent spending keeps the 7-day forecast: the 3-day rate can add a warning, never remove one."""
    f = {**forecast(projected=150.0), "days_elapsed": 14, "daily_rate_usd": 6.5, "last_3_days_usd": 3.0}
    assert kinds(decide_team(facts(forecast=f))) == ["warn_user"]


def test_a_failed_read_means_nothing_is_decided():
    f = facts(forecast=forecast(balance=50, spent=41, projected=65), idle_pods=[idle_pod()],
              problems=["usage: unknown team"])
    assert decide_team(f) == []


def test_the_same_facts_always_give_the_same_actions():
    f = facts(idle_pods=[idle_pod()], anomalies=[jump()], forecast=forecast(balance=50, spent=41, projected=65))
    assert decide_team(f) == decide_team(f)


# ---------------------------------------------------------------- the text
def texts(f):
    return {a.kind: templates.write(a.kind, a.facts) for a in decide_team(f)}


def test_every_proposal_text_has_the_four_lines():
    f = facts(forecast=forecast(balance=50, spent=41, projected=65), idle_pods=[idle_pod()],
              anomalies=[jump()], **sibling_move())
    out = texts(f)
    assert set(out) == {"propose_pod_stop", "propose_key_disable"}  # the pod saves enough: no move, no warning
    assert all(not reason_missing(t) for t in out.values())
    move = texts(facts(forecast=forecast(balance=50, spent=41, projected=65), **sibling_move()))
    assert not reason_missing(move["propose_budget_change"])
    assert "$15.00 from FYP Team 1 to FYP Team 2" in move["propose_budget_change"]


def test_the_warning_names_the_top_spenders_and_the_runout():
    f = facts(forecast=forecast(balance=50, spent=41, projected=65, runout=4.0))
    text = texts(f)["warn_user"]
    assert "Omar's RTX A4000 pod" in text and "$65.00" in text and "about 4 days" in text


# ---------------------------------------------------------------- on the seeded database
NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def mock_providers(monkeypatch):
    monkeypatch.setattr(adapters_pkg, "adapter_mode", lambda: "mock")
    WORLD.reset()
    yield
    WORLD.reset()


def test_a_dry_run_on_the_seed_changes_nothing(session, mock_providers, fresh_sync):
    before = len(session.exec(select(Escalation)).all()), len(session.exec(select(Notification)).all())
    out = review_team(session, seed_id("fyp2"), NOW, act=False)
    assert out.problems == [] and out.results == []
    assert out.actions, "FYP Team 2 (spent $41 of $50) should get at least one action"
    after = len(session.exec(select(Escalation)).all()), len(session.exec(select(Notification)).all())
    assert before == after


def test_a_review_on_the_seed_acts_and_a_second_one_is_stopped_by_the_cooldown(session, mock_providers, fresh_sync):
    first = review_team(session, seed_id("fyp2"), NOW)
    assert first.results and all(r["status"] == "ok" for r in first.results)
    assert any(r.get("created") or r.get("sent") for r in first.results)
    second = review_team(session, seed_id("fyp2"), NOW)
    assert not any(r.get("created") or r.get("sent") for r in second.results)  # nothing new in 24 hours


def test_an_unknown_team_is_a_problem_not_a_crash(session, mock_providers, fresh_sync):
    import uuid

    out = review_team(session, uuid.uuid4(), NOW)
    assert out.actions == [] and out.problems


def test_every_template_text_passes_the_number_check():
    """The fallback text must pass the same check the model's text has to pass."""
    from app.workflow.writer import check_text

    f = facts(forecast=forecast(balance=50, spent=41, projected=65, runout=4.0), idle_pods=[idle_pod()],
              anomalies=[jump()], **sibling_move())
    for a in decide_team(f) + decide_team(facts(forecast=forecast(balance=50, spent=41, projected=65, runout=4.0))) \
            + decide_team(facts(forecast=forecast(balance=50, spent=41, projected=65), **sibling_move())):
        assert check_text(a.kind, a.facts, templates.write(a.kind, a.facts)) == [], a.kind

def test_stale_sync_on_the_seed_decides_nothing_and_writes_nothing(session, mock_providers):
    """No sync run has finished (the seed has none): the numbers may be old, so nothing is proposed."""
    before = len(session.exec(select(Escalation)).all()), len(session.exec(select(Notification)).all())
    out = review_team(session, seed_id("fyp2"), NOW)
    assert out.actions == [] and out.results == []
    assert any("stale" in p for p in out.problems)
    after = len(session.exec(select(Escalation)).all()), len(session.exec(select(Notification)).all())
    assert before == after
