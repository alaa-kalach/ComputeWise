"""A6 + A7 through the HTTP API: escalations, notifications, reports, and the real actions
behind an approval (stop a pod, disable a key, move budget). Seed data, mock providers."""
import re
from decimal import Decimal

import pytest
from sqlmodel import select

import app.adapters as adapters_pkg
from app.access import pods as pods_mod
from app.access.pods import available_budget
from app.adapters.mock import WORLD
from app.insight.wiring import escalation_service
from app.models import AccessRequest, AuditLog, IssuedResource, Notification, Provider, RequestStatus, ResourceStatus
from tests.conftest import auth, seed_id

PROF_A, PROF_B, DEPT = str(seed_id("prof_a")), str(seed_id("prof_b")), str(seed_id("dept"))
FYP1, FYP2, LAB = seed_id("fyp1"), seed_id("fyp2"), seed_id("research_lab")
OMAR = seed_id("u_omar")
MONEY = re.compile(r"^-?\d+\.\d{4}$")


@pytest.fixture(autouse=True)
def mock_providers(monkeypatch):
    monkeypatch.setattr(adapters_pkg, "adapter_mode", lambda: "mock")
    WORLD.reset()
    pods_mod._gpu_cache.clear()
    yield
    WORLD.reset()


def propose(session, kind, target, professor=PROF_A, department=None, team=FYP1, payload=None):
    e, _ = escalation_service(session).create(
        kind, target, "ISSUE: x\nEVIDENCE: y\nPROPOSED ACTION: z\nIF IGNORED: w",
        professor, department_id=department, team_id=str(team) if team else None, payload=payload)
    return e


def decide(client, e, who, action="approve", **json):
    return client.post(f"/escalations/{e.id}/{action}", headers=auth(who), json=json or None)


def audits(session, action):
    return list(session.exec(select(AuditLog).where(AuditLog.action == action)).all())


# ---------------------------------------------------------------- escalations: who sees what
def test_each_recipient_sees_only_his_escalations(client, session):
    mine = propose(session, "propose_pod_stop", "pod-1")
    other = propose(session, "propose_pod_stop", "pod-2", professor=PROF_B, team=LAB)
    dept = propose(session, "escalate_to_department", PROF_A, department=DEPT, team=None)

    ids = lambda who: {x["id"] for x in client.get("/escalations", headers=auth(who)).json()}
    assert ids("karim") == {mine.id}
    assert ids("rania") == {other.id}
    assert ids("dana") == {dept.id}
    assert ids("omar") == set()
    row = client.get("/escalations", headers=auth("karim")).json()[0]
    assert row["status"] == "pending" and row["group_id"] == str(FYP1) and row["created_at"].endswith(("Z", "+00:00"))


def test_status_filter(client, session):
    e = propose(session, "propose_pod_stop", "pod-1")
    assert client.get("/escalations?status=approved", headers=auth("karim")).json() == []
    assert len(client.get("/escalations?status=pending", headers=auth("karim")).json()) == 1
    assert client.get("/escalations?status=nope", headers=auth("karim")).status_code == 422
    assert e.id


# ---------------------------------------------------------------- deciding
def test_reject_with_a_note_changes_nothing_and_is_audited(client, session):
    e = propose(session, "propose_pod_stop", "pod-1")
    r = decide(client, e, "karim", "reject", note="not now")
    assert r.status_code == 200 and r.json()["status"] == "rejected" and r.json()["note"] == "not now"
    assert [a for a in audits(session, "escalation.reject") if a.target_id == e.id]


def test_department_acknowledges_an_escalation_to_it(client, session):
    e = propose(session, "escalate_to_department", PROF_A, department=DEPT, team=None)
    r = decide(client, e, "dana")
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["result"] == {"acknowledged": True}


@pytest.mark.parametrize("who, code", [("rania", 404), ("omar", 403), ("dana", 403)])
def test_only_the_recipient_decides(client, session, who, code):
    e = propose(session, "propose_pod_stop", "pod-1")
    assert decide(client, e, who).status_code == code


def test_unknown_and_already_decided(client, session):
    e = propose(session, "escalate_to_department", PROF_A, department=DEPT, team=None)
    assert client.post(f"/escalations/{seed_id('nothing')}/approve", headers=auth("dana")).status_code == 404
    assert decide(client, e, "dana").status_code == 200
    assert decide(client, e, "dana").status_code == 409


# ---------------------------------------------------------------- the real actions
def launch_pod(client, who="omar"):
    r = client.post("/pods", headers=auth(who), json={"group_id": str(FYP1), "gpu_type_id": "RTX A4000", "cloud": "community"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.mark.usefixtures("fresh_sync")  # launching a pod needs a fresh sync
def test_approving_a_pod_stop_stops_the_pod(client, session):
    pod_id = launch_pod(client)
    e = propose(session, "propose_pod_stop", pod_id)
    r = decide(client, e, "karim")
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    assert session.get(IssuedResource, pod_id).status == ResourceStatus.stopped
    assert [a for a in audits(session, "pod.stop") if a.target_id == pod_id]


def test_approving_a_key_disable_disables_the_key(client, session):
    req = session.exec(select(AccessRequest).where(
        AccessRequest.user_id == OMAR, AccessRequest.group_id == FYP1, AccessRequest.provider == Provider.openrouter)).one()
    req.status = RequestStatus.approved
    session.add(req)
    session.flush()
    key_id = client.post("/keys", headers=auth("omar"), json={"group_id": str(FYP1)}).json()["resource_id"]
    e = propose(session, "propose_key_disable", key_id)
    r = decide(client, e, "karim")
    assert r.json()["status"] == "approved", r.text
    assert session.get(IssuedResource, key_id).status == ResourceStatus.disabled


def test_approving_a_budget_move_moves_the_money(client, session):
    a0, b0 = available_budget(session, FYP1, None), available_budget(session, FYP2, None)
    e = propose(session, "propose_budget_change", "fyp1->fyp2",
                payload={"from_team_id": str(FYP1), "to_team_id": str(FYP2), "amount_usd": 1})
    r = decide(client, e, "karim")
    assert r.json()["status"] == "approved", r.text
    assert available_budget(session, FYP1, None) == a0 - Decimal(1)
    assert available_budget(session, FYP2, None) == b0 + Decimal(1)


def test_an_action_that_cannot_be_done_fails_cleanly(client, session):
    # too much money: the escalation becomes `failed`, with the reason, and nothing moves
    a0 = available_budget(session, FYP1, None)
    e = propose(session, "propose_budget_change", "fyp1->fyp2",
                payload={"from_team_id": str(FYP1), "to_team_id": str(FYP2), "amount_usd": 99999})
    r = decide(client, e, "karim")
    assert r.status_code == 200 and r.json()["status"] == "failed" and "left" in r.json()["result"]["error"]
    assert available_budget(session, FYP1, None) == a0


def test_a_professor_cannot_act_on_another_professors_team(client, session):
    maya_pod = str(seed_id("res_maya_pod"))  # in Research Lab (Prof B)
    e = propose(session, "propose_pod_stop", maya_pod)  # addressed to Karim, but not his team
    r = decide(client, e, "karim")
    assert r.json()["status"] == "failed" and "do not manage" in r.json()["result"]["error"]
    assert session.get(IssuedResource, maya_pod).status == ResourceStatus.running


# ---------------------------------------------------------------- notifications
def test_notifications_are_scoped_and_can_be_marked_read(client, session):
    n = Notification(group_id=FYP1, message="FYP Team 1 spent 80%. Omar is the top spender.", level="warning")
    session.add(n)
    session.flush()
    for who in ("omar", "karim"):
        got = client.get("/notifications", headers=auth(who)).json()
        assert [x["id"] for x in got] == [str(n.id)] and got[0]["read"] is False
    assert client.get("/notifications", headers=auth("rania")).json() == []
    assert client.post(f"/notifications/{n.id}/read", headers=auth("rania")).status_code == 404
    r = client.post(f"/notifications/{n.id}/read", headers=auth("omar"))
    assert r.status_code == 200 and r.json()["read"] is True
    assert client.get("/notifications?unread_only=true", headers=auth("omar")).json() == []


# ---------------------------------------------------------------- reports
def test_weekly_report_by_role(client):
    week = "2026-11-02"
    dept = client.get(f"/reports/weekly?week_start={week}", headers=auth("dana")).json()
    prof = client.get(f"/reports/weekly?week_start={week}", headers=auth("karim")).json()
    assert dept["week_start"] == week and {r["professor_id"] for r in dept["rows"]} == {PROF_A, PROF_B}
    assert [r["professor_id"] for r in prof["rows"]] == [PROF_A]
    for r in dept["rows"]:
        assert all(MONEY.match(r[k]) for k in ("this_week_usd", "last_week_usd", "billable_usd", "observed_usd"))
        assert all(set(g) == {"group_id", "this_week_usd", "last_week_usd", "change_pct"} for g in r["groups"])
    assert set(dept["escalations"]) == {"pending", "approved", "rejected", "failed"}
    assert client.get("/reports/weekly", headers=auth("omar")).status_code == 403


def test_billing_report_json_and_csv(client):
    dept = client.get("/reports/billing?period=2026-11", headers=auth("dana")).json()
    assert dept["period"] == "2026-11" and dept["totals"]["professor_id"] == "TOTAL"
    assert all(MONEY.match(dept["totals"][k]) for k in ("billable", "observed", "unassigned", "total", "openrouter", "runpod"))
    assert sum(Decimal(r["total"]) for r in dept["rows"]) == Decimal(dept["totals"]["total"])
    mine = client.get("/reports/billing?period=2026-11", headers=auth("karim")).json()
    assert [r["professor_id"] for r in mine["rows"]] == [PROF_A]

    csv = client.get("/reports/billing?period=2026-11&format=csv", headers=auth("dana"))
    assert csv.headers["content-type"].startswith("text/csv") and "attachment" in csv.headers["content-disposition"]
    assert csv.text.splitlines()[0].startswith("professor_id,professor_name,period")
    assert client.get("/reports/billing?period=2026-11", headers=auth("omar")).status_code == 403
    assert client.get("/reports/billing?period=Nov", headers=auth("dana")).status_code == 422


def test_trend_is_for_the_department_only(client):
    rows = client.get("/reports/trend", headers=auth("dana")).json()
    assert rows and all(MONEY.match(r["total"]) for r in rows)
    assert [r["period"] for r in rows] == sorted(r["period"] for r in rows)
    assert client.get("/reports/trend", headers=auth("karim")).status_code == 403


def test_reports_never_show_another_department(client, session):
    """A second department (as the platform admin can now enroll) with a professor who spent
    $500: Dana, admin of Computer Science only, sees none of it in any report."""
    from datetime import date, timedelta

    from app.core.crypto import encrypt
    from app.models import (Department, Group, LedgerEntry, LedgerType, OwnerType, Professor, Provider,
                            ProviderCredential, ScopeType, User)

    before = {
        "billing": client.get("/reports/billing?period=2026-11", headers=auth("dana")).json(),
        "trend": client.get("/reports/trend", headers=auth("dana")).json(),
    }
    physics = Department(name="Physics")
    user = User(name="Prof. Physics", email="prof.physics@phys.example.edu")
    session.add_all([physics, user])
    session.flush()
    prof = Professor(department_id=physics.id, user_id=user.id)
    session.add(prof)
    session.flush()
    team = Group(professor_id=prof.id, name="Physics Team")
    account = ProviderCredential(owner_type=OwnerType.department, owner_id=physics.id, provider=Provider.runpod,
                                 secret_encrypted=encrypt("rpa_FAKE_physics"), label="Physics RunPod")
    session.add_all([team, account])
    session.flush()
    session.add(LedgerEntry(scope_type=ScopeType.group, scope_id=team.id, group_id=team.id, period="2026-11",
                            type=LedgerType.spend, amount=Decimal("-500"), provider=Provider.runpod,
                            credential_id=account.id))
    session.commit()

    today = date(2026, 11, 20)
    monday = (today - timedelta(days=today.weekday())).isoformat()
    weekly = client.get(f"/reports/weekly?week_start={monday}", headers=auth("dana")).json()
    assert str(prof.id) not in {r["professor_id"] for r in weekly["rows"]}
    assert "Prof. Physics" not in str(weekly)
    billing = client.get("/reports/billing?period=2026-11", headers=auth("dana")).json()
    assert str(prof.id) not in {r["professor_id"] for r in billing["rows"]}
    assert billing["totals"] == before["billing"]["totals"]
    assert client.get("/reports/trend", headers=auth("dana")).json() == before["trend"]


# ---------------------------------------------------------------- the weekly summary (task 7)
class FakeLLM:
    """Stands in for app.agent.llm.LLM. Its text has no numbers, so it passes the number check."""
    calls: list = []
    error: Exception | None = None

    made_with: dict = {}

    def __init__(self, **kwargs):
        FakeLLM.made_with = kwargs

    def chat(self, messages, tools=None, cache_tag=""):
        FakeLLM.calls.append(messages[1]["content"])
        if FakeLLM.error:
            raise FakeLLM.error
        return {"content": "Spending went up last week.", "tool_calls": [], "usage": {"total_tokens": 80}}


@pytest.fixture
def fake_llm(monkeypatch):
    import app.agent.llm as llm_mod

    FakeLLM.calls, FakeLLM.error = [], None
    monkeypatch.setattr(llm_mod, "LLM", FakeLLM)
    return FakeLLM


def test_weekly_summary_for_the_department_is_made_once(client, fake_llm):
    # The test clock is Fri 2026-11-20, so the last full week starts Mon 2026-11-09.
    r = client.get("/reports/weekly/summary", headers=auth("dana"))
    assert r.status_code == 200
    out = r.json()
    assert (out["week_start"], out["text"]) == ("2026-11-09", "Spending went up last week.")
    # questions for the analyst, made by code from the same report: about professors, for the department
    assert out["questions"][0] == "Why did Prof. Karim Nassar's teams spend more last week than the week before?"
    assert all(p not in q for q in out["questions"] for p in (PROF_A, PROF_B))
    assert "Karim Nassar" in fake_llm.calls[0] and "Rania Khoury" in fake_llm.calls[0]
    assert fake_llm.made_with["max_attempts"] == 2  # a page can't wait through 5 attempts
    again = client.get("/reports/weekly/summary?week_start=2026-11-09", headers=auth("dana"))
    assert again.json()["text"] == "Spending went up last week." and len(fake_llm.calls) == 1


def test_a_professors_summary_covers_only_his_teams(client, fake_llm):
    r = client.get("/reports/weekly/summary", headers=auth("karim"))
    assert r.json()["text"] == "Spending went up last week."
    assert "Rania" not in fake_llm.calls[0] and "FYP Team 1" in fake_llm.calls[0]
    assert all("Research Lab" not in q for q in r.json()["questions"])  # his teams only


def test_no_summary_when_the_model_is_down(client, fake_llm):
    fake_llm.error = TimeoutError()
    r = client.get("/reports/weekly/summary", headers=auth("dana"))
    assert r.status_code == 200 and r.json()["text"] is None


def test_no_summary_for_a_week_that_is_not_over(client, fake_llm):
    r = client.get("/reports/weekly/summary?week_start=2026-11-16", headers=auth("dana"))
    assert r.json() == {"week_start": "2026-11-16", "text": None, "questions": []} and fake_llm.calls == []


def test_weekly_summary_rules(client, fake_llm):
    assert client.get("/reports/weekly/summary", headers=auth("omar")).status_code == 403
    # Not a Monday: each date would be a new model call
    assert client.get("/reports/weekly/summary?week_start=2026-11-10", headers=auth("dana")).status_code == 422
    assert fake_llm.calls == []


# ---------------------------------------------------------------- how proposals were received (task 12)
def test_proposal_report_counts_what_people_decided(client, session):
    approved = propose(session, "propose_pod_stop", "pod-1")
    rejected = propose(session, "propose_key_disable", "key-1")
    propose(session, "propose_pod_stop", "pod-2", team=FYP2)  # still waiting
    session.commit()
    assert decide(client, approved, "karim").status_code == 200
    assert decide(client, rejected, "karim", "reject", note="That spike was a planned run").status_code == 200

    mine = client.get("/reports/proposals", headers=auth("karim")).json()
    assert (mine["total"], mine["decided"], mine["waiting"], mine["approval_rate"]) == (3, 2, 1, 0.5)
    pods = next(k for k in mine["kinds"] if k["kind"] == "propose_pod_stop")
    # pod-1 isn't a real pod, so carrying out the approval fails: still a yes from Karim
    assert (pods["approved"] + pods["failed"], pods["pending"], pods["approval_rate"]) == (1, 1, 1.0)
    assert mine["recent_rejections"][0]["note"] == "That spike was a planned run"

    dept = client.get("/reports/proposals", headers=auth("dana")).json()
    assert dept["total"] == 3  # Karim's proposals are in Dana's department


def test_proposal_report_scope(client, session):
    propose(session, "propose_pod_stop", "pod-9", professor=PROF_B, team=LAB)  # Rania's
    session.commit()
    assert client.get("/reports/proposals", headers=auth("karim")).json()["total"] == 0
    assert client.get("/reports/proposals", headers=auth("rania")).json()["total"] == 1
    assert client.get("/reports/proposals", headers=auth("omar")).status_code == 403
    assert client.get("/reports/proposals?days=7", headers=auth("dana")).status_code == 422
    assert client.get("/reports/proposals?days=30", headers=auth("dana")).json()["days"] == 30


# ---------------------------------------------------------------- recent activity (professor dashboard)
def _log(session, action, target_type, target_id, actor=None, details=None):
    from app.core.audit import write_audit

    write_audit(session, actor, action, target_type, target_id, details or {})
    session.flush()


def test_activity_lists_only_my_teams_newest_first(client, session):
    _log(session, "pod.stop", "group", FYP1, actor=seed_id("u_karim"))
    _log(session, "ledger.adjustment", "group", FYP2, actor=seed_id("u_karim"),
         details={"group_id": str(FYP2), "kind": "top_up", "amount": "20", "note": "demo week"})
    _log(session, "pod.stop", "group", LAB)  # Rania's team: not mine
    r = client.get("/activity", headers=auth("karim"))
    assert r.status_code == 200
    rows = r.json()
    # the seed already has some audit events, so look at the two newest rows only
    assert [x["team_name"] for x in rows[:2]] == ["FYP Team 2", "FYP Team 1"]
    assert rows[0]["text"] == "Topped up the team by $20.00: demo week"  # how much, and why
    assert rows[0]["by"] == "Prof. Karim Nassar"
    assert all(x["team_name"] != "Research Lab" for x in rows)


def test_activity_leaves_out_noise_and_system_is_named(client, session):
    _log(session, "pod.state_sync", "group", FYP1)
    _log(session, "notification.warn", "group", FYP1)
    rows = client.get("/activity", headers=auth("karim")).json()
    assert rows[0]["text"] == "The team was warned about its budget"  # the newest; pod.state_sync is not shown
    assert rows[0]["by"] == "the system"


def test_activity_names_the_pod_and_the_reason(client, session):
    from app.core.audit import write_audit

    write_audit(session, None, "pod.stop", "issued_resource", seed_id("res_omar_pod"),
                {"group_id": FYP1, "user_id": seed_id("u_omar"), "by": "watchdog",
                 "reason": "team budget: less than 5 minutes left"})
    session.flush()
    (row,) = [x for x in client.get("/activity?days=1", headers=auth("karim")).json() if x["text"].startswith("Stopped")]
    assert row["text"] == "Stopped Omar Itani's pod (RTX A4000): team budget: less than 5 minutes left"
    assert row["team_name"] == "FYP Team 1" and row["by"] == "the system"


def test_activity_shows_the_budget_assistants_proposals(client, session):
    propose(session, "propose_pod_stop", str(seed_id("res_omar_pod")), professor=PROF_A, team=FYP1)
    session.commit()
    texts = [x["text"] for x in client.get("/activity?days=1", headers=auth("karim")).json()]
    assert "The budget assistant proposed to stop a pod" in texts


def test_activity_keeps_to_the_chosen_range(client, session):
    from datetime import datetime, timedelta, timezone

    from app.models import AuditLog

    now = datetime.now(timezone.utc)
    for days_ago, action in [(0, "pod.stop"), (3, "key.revoke"), (20, "ledger.adjustment")]:
        session.add(AuditLog(actor_id=seed_id("u_karim"), action=action, target_type="group",
                             target_id=str(FYP1), details={}, at=now - timedelta(days=days_ago, minutes=5)))
    session.flush()

    def actions(days):
        r = client.get(f"/activity?days={days}&limit=50", headers=auth("karim"))
        assert r.status_code == 200
        return [x["at"] for x in r.json()]

    day, week, month = actions(1), actions(7), actions(30)
    assert len(day) < len(week) < len(month)  # each range adds the older event
    cutoff = (now - timedelta(days=1)).isoformat()
    assert all(at >= cutoff[:19] for at in day)
    assert client.get("/activity?days=3", headers=auth("karim")).status_code == 422  # only 1, 7, 30 or 90
    assert client.get("/activity?days=90", headers=auth("karim")).status_code == 200  # as far as the analyst reads


def test_activity_is_not_for_students(client, session):
    assert client.get("/activity", headers=auth("omar")).status_code == 403
    assert client.get("/activity?view=department", headers=auth("omar")).status_code == 403
    assert client.get("/activity?view=department", headers=auth("karim")).status_code == 403  # not an admin


# ---------------------------------------------------------------- recent activity (department dashboard)
def test_the_department_sees_every_professors_teams(client, session):
    _log(session, "pod.stop", "group", FYP1, actor=seed_id("u_karim"))
    _log(session, "pod.stop", "group", LAB, actor=seed_id("u_rania"))
    rows = client.get("/activity?days=1", headers=auth("dana")).json()
    teams = {x["team_name"] for x in rows}
    assert {"FYP Team 1", "Research Lab"} <= teams
    (lab,) = [x for x in rows if x["team_name"] == "Research Lab"]
    assert lab["professor_name"] == "Prof. Rania Khoury"


def test_the_department_sees_its_own_actions_too(client, session):
    from app.models import CredentialGrant

    grant = session.exec(select(CredentialGrant).where(
        CredentialGrant.credential_id == seed_id("cred_dept_rp"), CredentialGrant.professor_id == PROF_B)).one()
    r = client.patch(f"/credentials/{seed_id('cred_dept_rp')}/grants/{grant.id}", headers=auth("dana"),
                     json={"ceiling_usd": "120"})
    assert r.status_code == 200
    rows = client.get("/activity?days=1", headers=auth("dana")).json()
    assert rows[0]["text"] == "Changed Prof. Rania Khoury's ceiling on CS Department RunPod: $200.00 a month → $120.00 a month"
    assert rows[0]["professor_name"] == "Prof. Rania Khoury" and rows[0]["by"] == "Dana Haddad"
    # ...and Rania never sees department actions in her own list
    assert all("ceiling" not in x["text"] for x in client.get("/activity?days=1", headers=auth("rania")).json())


def test_the_department_can_look_at_one_professor(client, session):
    _log(session, "pod.stop", "group", FYP1, actor=seed_id("u_karim"))
    _log(session, "pod.stop", "group", LAB, actor=seed_id("u_rania"))
    rows = client.get(f"/activity?days=1&professor_id={PROF_B}", headers=auth("dana")).json()
    assert rows and all(x["professor_name"] == "Prof. Rania Khoury" for x in rows)
    other = "00000000-0000-0000-0000-000000000001"
    assert client.get(f"/activity?professor_id={other}", headers=auth("dana")).status_code == 404
