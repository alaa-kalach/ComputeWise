"""Grant ceilings are enforced (budget/grants.py): the most one professor may spend through one
department account each month.

Seed, this month:
  Prof. A (Karim)  dept OpenRouter, ceiling $150: Sara's FYP1 key spent $8.50
                   dept RunPod,     ceiling $300: Omar's pod $12.30 + Lina's pod $41 = $53.30
  Prof. B (Rania)  dept RunPod,     ceiling $200: Maya's pod (running, $1.64/h) spent $22
The tests lower a ceiling to just above (or at) what was spent, so the team budgets have plenty
left and only the grant ceiling can be the reason.
"""

from decimal import Decimal as D

import pytest
from sqlmodel import select

import app.adapters as adapters
from app.access import pods as pods_mod
from app.adapters import ResourceState
from app.adapters.mock import WORLD
from app.core.config import get_settings
from app.jobs.sync import run_sync
from app.models import AuditLog, CredentialGrant, Notification, ResourceStatus
from tests.conftest import auth, seed_id
from tests.access.test_keys import approve_omar
from tests.jobs.test_enforcement import MAYA_POD, OMAR_POD, SARA_FYP1_KEY, at_provider, resource

DEPT_OR, DEPT_RP = seed_id("cred_dept_or"), seed_id("cred_dept_rp")
PROF_A, PROF_B = seed_id("prof_a"), seed_id("prof_b")
FYP1, LAB = seed_id("fyp1"), seed_id("research_lab")


@pytest.fixture(autouse=True)
def mock_world(monkeypatch):
    monkeypatch.setattr(adapters, "adapter_mode", lambda: "mock")
    monkeypatch.setattr(get_settings(), "job_secret", "test-job-secret")
    WORLD.reset()
    pods_mod._gpu_cache.clear()
    yield WORLD
    WORLD.reset()


def grant(session, credential_id, professor_id) -> CredentialGrant:
    return session.exec(select(CredentialGrant).where(
        CredentialGrant.credential_id == credential_id, CredentialGrant.professor_id == professor_id)).one()


def set_ceiling(client, session, credential_id, professor_id, ceiling: str | None):
    g = grant(session, credential_id, professor_id)
    r = client.patch(f"/credentials/{credential_id}/grants/{g.id}", headers=auth("dana"), json={"ceiling_usd": ceiling})
    assert r.status_code == 200, r.text
    return g


def grant_audits(session, action, grant_id):
    return list(session.exec(select(AuditLog).where(
        AuditLog.action == action, AuditLog.target_id == str(grant_id))).all())


def lab_notices(session):
    return [n for n in session.exec(select(Notification).where(Notification.group_id == LAB)).all()
            if "monthly limit" in n.message]


# ====================================================================== pods
def test_a_reached_ceiling_stops_the_professors_pods_on_that_account(client, session):
    pod = at_provider(session, MAYA_POD)  # no new spend: Prof. B has spent $22 on the dept RunPod
    g = set_ceiling(client, session, DEPT_RP, PROF_B, "22")
    omar = at_provider(session, OMAR_POD)  # Prof. A, same account, his own ceiling: untouched

    result = run_sync(session)

    assert pod.state is ResourceState.disabled
    db_pod = resource(session, MAYA_POD)
    assert db_pod.status == ResourceStatus.stopped and db_pod.details["stopped_by"] == "watchdog"
    stop = [a for a in session.exec(select(AuditLog).where(
        AuditLog.action == "pod.stop", AuditLog.target_id == str(MAYA_POD))).all()][-1]
    assert stop.details["reason"] == "grant ceiling: less than 5 minutes left"
    assert omar.state is ResourceState.active
    assert result.watchdog.pods_stopped == 1

    (done,) = grant_audits(session, "grant.exhausted", g.id)
    assert done.details["professor_id"] == str(PROF_B) and D(str(done.details["spent"])) == D("22")
    (notice,) = lab_notices(session)
    assert notice.level == "critical" and "$22.00" in notice.message


def test_pods_stop_with_less_than_5_minutes_of_the_ceiling_left(client, session):
    pod = at_provider(session, MAYA_POD)
    set_ceiling(client, session, DEPT_RP, PROF_B, "22.10")  # $0.10 < 5 min of $1.64/h ($0.1367)
    run_sync(session)
    assert pod.state is ResourceState.disabled


def test_pods_keep_running_with_more_than_5_minutes_of_the_ceiling_left(client, session):
    pod = at_provider(session, MAYA_POD)
    g = set_ceiling(client, session, DEPT_RP, PROF_B, "22.20")  # $0.20: about 7 minutes
    run_sync(session)
    assert pod.state is ResourceState.active
    assert resource(session, MAYA_POD).status == ResourceStatus.running
    assert grant_audits(session, "grant.warn", g.id)  # past 80%: the department hears of it
    assert not grant_audits(session, "grant.exhausted", g.id)
    assert lab_notices(session) == []  # the team only hears at 100%


def test_told_once_and_a_raised_ceiling_rearms_it(client, session):
    at_provider(session, MAYA_POD)
    g = set_ceiling(client, session, DEPT_RP, PROF_B, "22")
    run_sync(session)
    run_sync(session)
    assert len(grant_audits(session, "grant.exhausted", g.id)) == 1
    assert len(lab_notices(session)) == 1

    set_ceiling(client, session, DEPT_RP, PROF_B, "25")  # raised...
    set_ceiling(client, session, DEPT_RP, PROF_B, "22")  # ...and lowered again: told again
    run_sync(session)
    assert len(grant_audits(session, "grant.exhausted", g.id)) == 2


def test_no_ceiling_means_no_grant_limit(client, session):
    pod = at_provider(session, MAYA_POD)
    g = set_ceiling(client, session, DEPT_RP, PROF_B, None)
    run_sync(session)
    assert pod.state is ResourceState.active
    assert not grant_audits(session, "grant.warn", g.id) and not grant_audits(session, "grant.exhausted", g.id)


# ====================================================================== keys
def test_a_reached_ceiling_caps_the_professors_keys(client, session):
    key = at_provider(session, SARA_FYP1_KEY)  # usage $8.50, all of Prof. A's dept OpenRouter spend
    set_ceiling(client, session, DEPT_OR, PROF_A, "8.5")
    run_sync(session)
    assert key.limit_usd == D("8.5")
    assert resource(session, SARA_FYP1_KEY).status == ResourceStatus.capped


def test_a_key_limit_never_passes_what_is_left_of_the_ceiling(client, session):
    key = at_provider(session, SARA_FYP1_KEY)
    set_ceiling(client, session, DEPT_OR, PROF_A, "9")  # $0.50 left of it (Sara's own budget: $11.50)
    run_sync(session)
    assert key.limit_usd == D("9")  # 8.50 used + 0.50
    assert resource(session, SARA_FYP1_KEY).status == ResourceStatus.active


def test_raising_the_ceiling_reopens_a_capped_key(client, session):
    key = at_provider(session, SARA_FYP1_KEY)
    set_ceiling(client, session, DEPT_OR, PROF_A, "8.5")
    run_sync(session)
    set_ceiling(client, session, DEPT_OR, PROF_A, "150")
    run_sync(session)
    assert resource(session, SARA_FYP1_KEY).status == ResourceStatus.active
    assert key.limit_usd == D("20")  # back to Sara's own budget: 8.50 used + 11.50 left


# ====================================================================== pre-launch check
def test_a_launch_is_refused_when_the_ceiling_cant_pay_for_an_hour(client, session, fresh_sync):
    # Prof. A has spent $53.30 on the dept RunPod, and Omar's pod ($0.17/h + storage) is running.
    set_ceiling(client, session, DEPT_RP, PROF_A, "53.40")
    r = client.post("/pods", headers=auth("omar"),
                    json={"group_id": str(FYP1), "gpu_type_id": "RTX A4000", "cloud": "community"})
    assert r.status_code == 409
    body = r.json()
    assert body["reason"] == "grant_ceiling"
    assert "monthly limit" in body["detail"] and "1 running pod" in body["detail"]


def test_the_launch_form_counts_the_ceiling(client, session):
    set_ceiling(client, session, DEPT_RP, PROF_A, "53.30")  # nothing left of it
    r = client.get(f"/runpod/gpus?group_id={FYP1}", headers=auth("omar"))
    assert r.status_code == 200
    assert all(g["affordable_hours"] in (None, "0.0") for g in r.json())


def test_a_new_key_never_gets_more_than_what_is_left_of_the_ceiling(client, session):
    approve_omar(session)
    set_ceiling(client, session, DEPT_OR, PROF_A, "10")  # $1.50 left of it; Omar's budget is bigger
    r = client.post("/keys", headers=auth("omar"), json={"group_id": str(FYP1)})
    assert r.status_code == 201, r.text
    assert D(r.json()["limit_usd"]) == D("1.5")


def test_a_key_is_not_issued_when_the_ceiling_is_used_up(client, session):
    approve_omar(session)
    set_ceiling(client, session, DEPT_OR, PROF_A, "8.5")
    r = client.post("/keys", headers=auth("omar"), json={"group_id": str(FYP1)})
    assert r.status_code == 409
    assert "monthly limit" in r.json()["detail"]


# ====================================================================== what the department sees
def test_the_department_sees_how_much_of_each_ceiling_is_used(client):
    creds = client.get("/credentials", headers=auth("dana")).json()
    (rp,) = [c for c in creds if c["id"] == str(DEPT_RP)]
    used = {g["professor_id"]: g["spent_this_month_usd"] for g in rp["grants"]}
    assert D(used[str(PROF_A)]) == D("53.30") and D(used[str(PROF_B)]) == D("22")
