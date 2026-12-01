"""Long-stopped pods: warn the team at 23 days, ask the professor to delete at 30 (Person 2).

The seed's Lina pod (FYP Team 2, Karim's) is stopped, with a pod.stop audit entry on
2026-11-10 10:00 UTC. Times below count from that stop.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import select

import app.adapters as adapters
from app.adapters import ResourceState
from app.adapters.mock import WORLD, MockResource
from app.core.config import get_settings
from app.jobs.stale_pods import flag_long_stopped_pods
from app.jobs.sync import run_sync
from app.models import AuditLog, Escalation, IssuedResource, Notification, ResourceStatus
from tests.conftest import auth, seed_id

LINA_POD, OMAR_POD = seed_id("res_lina_pod"), seed_id("res_omar_pod")
FYP2 = seed_id("fyp2")
STOPPED = datetime(2026, 11, 10, 10, 0, tzinfo=timezone.utc)  # the seed's pod.stop for Lina's pod


def day(n: int, hours: int = 1) -> datetime:
    return STOPPED + timedelta(days=n, hours=hours)


@pytest.fixture(autouse=True)
def mock_world(monkeypatch):
    monkeypatch.setattr(adapters, "adapter_mode", lambda: "mock")  # never call a real provider
    monkeypatch.setattr(get_settings(), "job_secret", "test-job-secret")
    WORLD.reset()
    yield WORLD
    WORLD.reset()


def notes(session):
    return list(session.exec(select(Notification).where(Notification.group_id == FYP2)).all())


def proposals(session, pod=LINA_POD):
    return list(session.exec(select(Escalation).where(
        Escalation.kind == "propose_pod_terminate", Escalation.target == str(pod))).all())


def at_runpod(session, pod_id, state=ResourceState.disabled):
    r = session.get(IssuedResource, pod_id)
    WORLD.resources[r.external_ref] = MockResource(
        provider=r.provider, name="seed", user_id=str(r.user_id), group_id=str(r.group_id), state=state)
    return WORLD.resources[r.external_ref]


def flag(session, now):
    out = flag_long_stopped_pods(session, now)
    session.commit()
    return out


# ---------------------------------------------------------------- warn at 23, propose at 30
def test_nothing_before_23_days(session):
    assert flag(session, day(22)) == {"warned": 0, "proposed": 0}
    assert notes(session) == [] and proposals(session) == []


def test_at_23_days_the_team_is_told_once_to_save_the_files(session):
    assert flag(session, day(23)) == {"warned": 1, "proposed": 0}
    (note,) = notes(session)
    assert "Lina" in note.message and "23 days" in note.message and "/workspace" in note.message
    assert "$4.03 a month" in note.message  # 0.0056/h x 24 x 30
    assert proposals(session) == []

    assert flag(session, day(25)) == {"warned": 0, "proposed": 0}  # not every 5 minutes
    assert len(notes(session)) == 1
    audit = session.exec(select(AuditLog).where(AuditLog.action == "pod.stale_warn")).one()
    assert audit.actor_id is None and audit.target_id == str(LINA_POD)


def test_at_30_days_the_professor_is_asked_to_delete_it_once(session):
    flag(session, day(23))
    assert flag(session, day(30)) == {"warned": 0, "proposed": 1}
    (e,) = proposals(session)
    assert e.status == "pending" and e.recipient_type == "professor" and e.recipient_id == seed_id("prof_a")
    for label in ("ISSUE:", "EVIDENCE:", "PROPOSED ACTION:", "IF IGNORED:"):
        assert label in e.reason
    assert "30 days" in e.reason and "stopped since 2026-11-10" in e.reason

    assert flag(session, day(31)) == {"warned": 0, "proposed": 0}
    assert len(proposals(session)) == 1 and len(notes(session)) == 1


def test_a_pod_found_at_30_days_gets_both_in_one_run(session):
    assert flag(session, day(40)) == {"warned": 1, "proposed": 1}


def test_a_running_pod_is_never_flagged(session):
    assert flag(session, day(90)) == {"warned": 1, "proposed": 1}  # only Lina's: Omar's pod runs
    assert proposals(session, OMAR_POD) == []


def test_starting_and_stopping_again_starts_the_clock_over(session):
    flag(session, day(30))
    pod = session.get(IssuedResource, LINA_POD)
    # Lina starts it on day 31 and stops it on day 32: a new stop.
    pod.status = ResourceStatus.stopped
    session.add(pod)
    restop = day(32)
    session.add(AuditLog(action="pod.stop", target_type="issued_resource", target_id=str(LINA_POD),
                         details={"by": "owner"}, at=restop))
    session.commit()

    assert flag(session, restop + timedelta(days=22)) == {"warned": 0, "proposed": 0}
    assert flag(session, restop + timedelta(days=23)) == {"warned": 1, "proposed": 0}
    assert len(notes(session)) == 2


def test_stopped_by_runpod_counts_from_the_state_sync_entry(session):
    pod = session.get(IssuedResource, OMAR_POD)
    pod.status = ResourceStatus.stopped
    session.add(pod)
    session.add(AuditLog(action="pod.state_sync", target_type="issued_resource", target_id=str(OMAR_POD),
                         details={"now": "stopped", "by": "provider"}, at=STOPPED + timedelta(days=5)))
    session.commit()

    flag(session, STOPPED + timedelta(days=5 + 22))
    assert session.get(IssuedResource, OMAR_POD).details.get("stale_warned_for") is None
    flag(session, STOPPED + timedelta(days=5 + 23, hours=1))
    assert session.get(IssuedResource, OMAR_POD).details.get("stale_warned_for") is not None


def test_a_stop_with_no_audit_entry_counts_from_the_first_sync_that_sees_it(session):
    pod = session.get(IssuedResource, OMAR_POD)
    pod.status = ResourceStatus.stopped  # no audit entry: we don't know when
    session.add(pod)
    session.commit()

    first = day(100)
    flag(session, first)
    assert proposals(session, OMAR_POD) == []  # not flagged from an unknown date
    assert session.get(IssuedResource, OMAR_POD).details["stopped_seen_at"] == first.isoformat()
    flag(session, first + timedelta(days=30, hours=1))
    assert len(proposals(session, OMAR_POD)) == 1


# ---------------------------------------------------------------- the professor decides
def test_approving_terminates_the_pod_and_audits_it(client, session):
    world_pod = at_runpod(session, LINA_POD)
    flag(session, day(30))
    (e,) = proposals(session)

    r = client.post(f"/escalations/{e.id}/approve", headers=auth("karim"))
    assert r.json()["status"] == "approved", r.text
    assert session.get(IssuedResource, LINA_POD).status == ResourceStatus.terminated
    assert world_pod.state is ResourceState.gone
    audit = session.exec(select(AuditLog).where(AuditLog.action == "pod.terminate")).one()
    assert audit.details["by"] == "escalation" and audit.actor_id is not None  # Karim, not the job


def test_a_pod_started_again_is_not_deleted(client, session):
    world_pod = at_runpod(session, LINA_POD)
    flag(session, day(30))
    (e,) = proposals(session)
    pod = session.get(IssuedResource, LINA_POD)
    pod.status = ResourceStatus.running  # Lina came back for her files
    session.add(pod)
    session.commit()

    r = client.post(f"/escalations/{e.id}/approve", headers=auth("karim"))
    assert r.json()["status"] == "failed" and "running" in r.json()["result"]["error"]
    assert session.get(IssuedResource, LINA_POD).status == ResourceStatus.running
    assert world_pod.state is ResourceState.disabled


def test_rejecting_deletes_nothing_and_is_not_asked_again(client, session):
    at_runpod(session, LINA_POD)
    flag(session, day(30))
    (e,) = proposals(session)
    r = client.post(f"/escalations/{e.id}/reject", headers=auth("karim"), json={"note": "she needs it"})
    assert r.json()["status"] == "rejected"
    assert session.get(IssuedResource, LINA_POD).status == ResourceStatus.stopped
    flag(session, day(60))
    assert len(proposals(session)) == 1  # once per stop, even after the 24 h cooldown


def test_another_professor_cannot_approve_it(client, session):
    at_runpod(session, LINA_POD)
    flag(session, day(30))
    (e,) = proposals(session)
    assert client.post(f"/escalations/{e.id}/approve", headers=auth("rania")).status_code in (403, 404)
    assert session.get(IssuedResource, LINA_POD).status == ResourceStatus.stopped


# ---------------------------------------------------------------- part of every sync
def test_the_sync_job_runs_the_check(session):
    at_runpod(session, LINA_POD)  # RunPod reports it stopped, so the sync keeps it stopped
    result = run_sync(session, now=day(30))
    assert result.stale_pods == {"warned": 1, "proposed": 1}
    assert len(proposals(session)) == 1