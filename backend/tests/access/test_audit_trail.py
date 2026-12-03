"""A8: every action the design lists leaves an audit entry.

The design (Security and system rules) requires an audit entry for every approval, limit
change, key issue or revocation and pod stop; the Week 2 tasks add pod launch, start and
terminate, budget changes, top-ups and corrections, suspensions, professor and credential
changes. This file walks through each of them once, through the real HTTP API (or the sync
job, for the actions the system takes on its own), and checks three things per action:

  * exactly one new entry with the expected action name,
  * it points at the right target,
  * its actor is the person who did it (or None for the sync job / watchdog).

Other files check each feature's audit details in depth; this one is the checklist that
nothing on the list was forgotten. DESIGN_LIST at the bottom is checked against the tests.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlmodel import select

import app.adapters as adapters_pkg
from app.access import pods as pods_mod
from app.adapters.mock import WORLD
from app.core.config import get_settings
from app.insight.wiring import escalation_service
from app.jobs.sync import run_sync
from app.models import AccessRequest, AuditLog, IssuedResource, Provider, RequestStatus, ResourceStatus
from tests.conftest import auth, seed_id

pytestmark = pytest.mark.usefixtures("fresh_sync")  # pods are only launched while the sync is fresh

FYP1, FYP2, LAB = seed_id("fyp1"), seed_id("fyp2"), seed_id("research_lab")
OMAR, SARA, KARIM, RANIA, DANA = (seed_id(u) for u in ("u_omar", "u_sara", "u_karim", "u_rania", "u_dana"))
PROF_A, PROF_B = seed_id("prof_a"), seed_id("prof_b")
DEPT_OR = seed_id("cred_dept_or")
A4000 = {"group_id": str(FYP1), "gpu_type_id": "RTX A4000", "cloud": "community"}


@pytest.fixture(autouse=True)
def mock_providers(monkeypatch):
    monkeypatch.setattr(adapters_pkg, "adapter_mode", lambda: "mock")  # never a real provider
    monkeypatch.setattr(get_settings(), "job_secret", "test-job-secret")
    WORLD.reset()
    pods_mod._gpu_cache.clear()
    yield
    WORLD.reset()


@pytest.fixture
def accept_any_secret(monkeypatch):
    """Adding a credential checks the secret with the provider; accept it without a network call."""
    from app.access import credentials as creds_mod

    class Fake:
        def fetch_usage(self, refs):
            return {}

    monkeypatch.setattr(creds_mod, "get_adapter", lambda provider, secret: Fake())


# ---------------------------------------------------------------- helpers
class Trail:
    """Counts audit entries, so a test can ask for 'the entries this call added'."""

    def __init__(self, session):
        self.session = session
        self.mark()

    def mark(self) -> None:
        self.session.expire_all()
        self._seen = {a.id for a in self.session.exec(select(AuditLog)).all()}

    def new(self, action: str | None = None) -> list[AuditLog]:
        self.session.expire_all()
        rows = [a for a in self.session.exec(select(AuditLog)).all() if a.id not in self._seen]
        return [a for a in rows if action is None or a.action == action]

    def one(self, action: str, target, actor) -> AuditLog:
        rows = self.new(action)
        assert len(rows) == 1, f"expected one {action!r} entry, got {[(a.action, a.target_id) for a in self.new()]}"
        (entry,) = rows
        assert entry.target_id == str(target), f"{action}: target {entry.target_id} != {target}"
        assert entry.actor_id == actor, f"{action}: actor {entry.actor_id} != {actor}"
        assert entry.at is not None
        return entry


def signed_in(client, *who: str) -> None:
    """The first call links a token to the seed user and is itself audited (user.link_login);
    do it before marking, so each test measures only its own action."""
    for w in who:
        assert client.get("/me", headers=auth(w)).status_code == 200


@pytest.fixture
def trail(client, session) -> Trail:
    signed_in(client, "karim", "rania", "dana", "omar", "sara", "jad", "lina")
    return Trail(session)


def approve_omar_openrouter(session) -> None:
    req = session.exec(select(AccessRequest).where(
        AccessRequest.user_id == OMAR, AccessRequest.group_id == FYP1,
        AccessRequest.provider == Provider.openrouter)).one()
    req.status = RequestStatus.approved
    session.add(req)
    session.flush()


def jads_request(session) -> AccessRequest:
    return session.exec(select(AccessRequest).where(AccessRequest.status == RequestStatus.pending)).one()


def launch(client, trail) -> str:
    r = client.post("/pods", headers=auth("omar"), json=A4000)
    assert r.status_code == 201, r.text
    trail.mark()
    return r.json()["id"]


# ---------------------------------------------------------------- access requests
def test_request_access(client, trail):
    r = client.post("/access-requests", headers=auth("lina"), json={"group_id": str(FYP2), "provider": "openrouter"})
    assert r.status_code == 201, r.text
    trail.one("access_request.create", r.json()["id"], seed_id("u_lina"))


def test_approval(client, session, trail):
    req = jads_request(session)
    assert client.post(f"/access-requests/{req.id}/approve", headers=auth("karim")).status_code == 200
    trail.one("access_request.approve", req.id, KARIM)


def test_rejection(client, session, trail):
    req = jads_request(session)
    r = client.post(f"/access-requests/{req.id}/reject", headers=auth("karim"), json={"reason": "Not this term"})
    assert r.status_code == 200
    trail.one("access_request.reject", req.id, KARIM)


# ---------------------------------------------------------------- keys
def test_key_issue(client, session, trail):
    approve_omar_openrouter(session)
    trail.mark()
    r = client.post("/keys", headers=auth("omar"), json={"group_id": str(FYP1)})
    assert r.status_code == 201, r.text
    entry = trail.one("key.issue", r.json()["resource_id"], OMAR)
    assert r.json()["key"] not in str(entry.details)  # the secret is shown once, never logged


def test_key_revoke(client, trail):
    key = seed_id("res_sara_fyp1_key")
    assert client.post(f"/keys/{key}/revoke", headers=auth("karim")).status_code == 204
    trail.one("key.revoke", key, KARIM)


def test_limit_change_after_a_budget_change(client, session, trail):
    """A professor changes a member's budget (audited as budget.update); the next sync
    recalculates that member's key limit at OpenRouter (audited as key.set_limit, by the system)."""
    approve_omar_openrouter(session)
    key_id = client.post("/keys", headers=auth("omar"), json={"group_id": str(FYP1)}).json()["resource_id"]
    trail.mark()

    r = client.put(f"/groups/{FYP1}/members/{OMAR}/budget-policy", headers=auth("karim"), json={"monthly_amount": "30"})
    assert r.status_code == 200, r.text
    trail.one("budget.update", OMAR, KARIM)

    trail.mark()
    run_sync(session)
    entry = trail.one("key.set_limit", key_id, None)
    assert Decimal(entry.details["to"]) != Decimal(entry.details["from"])


def test_watchdog_cap_is_audited_without_an_actor(client, session, trail):
    """At 100% the key is capped with no human approval; the entry has no actor."""
    approve_omar_openrouter(session)
    body = client.post("/keys", headers=auth("omar"), json={"group_id": str(FYP1)}).json()
    res = session.get(IssuedResource, body["resource_id"])
    WORLD.spend(res.external_ref, Decimal(body["limit_usd"]))  # Omar spends all he has
    trail.mark()
    run_sync(session)
    trail.one("key.cap", res.id, None)


# ---------------------------------------------------------------- pods
def test_pod_launch(client, trail):
    r = client.post("/pods", headers=auth("omar"), json=A4000)
    assert r.status_code == 201, r.text
    trail.one("pod.launch", r.json()["id"], OMAR)


def test_pod_stop_by_the_professor(client, trail):
    pod = launch(client, trail)
    assert client.post(f"/pods/{pod}/stop", headers=auth("karim")).status_code == 200
    trail.one("pod.stop", pod, KARIM)


def test_pod_stop_by_its_owner(client, trail):
    pod = launch(client, trail)
    assert client.post(f"/pods/{pod}/stop", headers=auth("omar")).status_code == 200
    trail.one("pod.stop", pod, OMAR)


def test_pod_start(client, trail):
    pod = launch(client, trail)
    client.post(f"/pods/{pod}/stop", headers=auth("omar"))
    trail.mark()
    r = client.post(f"/pods/{pod}/start", headers=auth("omar"))
    assert r.status_code == 200, r.text
    trail.one("pod.start", pod, OMAR)


def test_pod_terminate(client, trail):
    pod = launch(client, trail)
    assert client.delete(f"/pods/{pod}", headers=auth("karim")).status_code == 204
    trail.one("pod.terminate", pod, KARIM)


def test_pod_stop_from_an_approved_escalation(client, session, trail):
    """The agent proposes, the professor approves: both the decision and the stop are logged,
    and the stop is attributed to the professor, not to the agent."""
    pod = launch(client, trail)
    e, _ = escalation_service(session).create(
        "propose_pod_stop", pod, "ISSUE: idle\nEVIDENCE: 0% GPU\nPROPOSED ACTION: stop\nIF IGNORED: $4/day",
        str(PROF_A), team_id=str(FYP1))
    trail.mark()
    assert client.post(f"/escalations/{e.id}/approve", headers=auth("karim")).json()["status"] == "approved"
    trail.one("escalation.approve", e.id, KARIM)
    trail.one("pod.stop", pod, KARIM)


def test_watchdog_pod_stop_without_an_actor(client, session, trail):
    pod = launch(client, trail)
    res = session.get(IssuedResource, pod)
    WORLD.spend(res.external_ref, 1000)  # far past the team's budget
    trail.mark()
    run_sync(session)
    entry = trail.one("pod.stop", pod, None)
    assert entry.details["by"] == "watchdog"
    assert session.get(IssuedResource, pod).status == ResourceStatus.stopped


# ---------------------------------------------------------------- groups and members
def test_member_suspend(client, trail):
    r = client.patch(f"/groups/{FYP1}/members/{OMAR}", headers=auth("karim"), json={"status": "suspended"})
    assert r.status_code == 200, r.text
    trail.one("member.suspend", FYP1, KARIM)


def test_member_add_and_remove(client, trail):
    r = client.post(f"/groups/{FYP2}/members", headers=auth("karim"),
                    json={"email": "new.student@students.example.edu", "name": "New Student"})
    assert r.status_code == 201, r.text
    trail.one("member.add", FYP2, KARIM)
    new_user = r.json()["user_id"]
    trail.mark()
    assert client.delete(f"/groups/{FYP2}/members/{new_user}", headers=auth("karim")).status_code == 204
    trail.one("member.remove", FYP2, KARIM)


# ---------------------------------------------------------------- budgets
def test_team_budget_change(client, trail):
    r = client.put(f"/groups/{FYP2}/budget-policy", headers=auth("karim"), json={"monthly_amount": "60", "rollover": True})
    assert r.status_code == 200, r.text
    trail.one("budget.update", FYP2, KARIM)


@pytest.mark.parametrize("kind, amount", [("top-ups", "20"), ("corrections", "-3")])
def test_top_up_and_correction(client, trail, kind, amount):
    r = client.post(f"/groups/{FYP1}/{kind}", headers=auth("karim"), json={"amount": amount, "note": "audit check"})
    assert r.status_code == 201, r.text
    trail.one("ledger.adjustment", FYP1, KARIM)


# ---------------------------------------------------------------- department and credentials
def test_professor_add_remove_and_budget_setting(client, trail):
    r = client.post("/professors", headers=auth("dana"), json={"email": "audit.prof@cs.example.edu", "name": "Prof. Audit"})
    assert r.status_code == 201, r.text
    prof = r.json()["id"]
    trail.one("professor.add", prof, DANA)

    trail.mark()
    r = client.put(f"/professors/{PROF_B}/budget-setting", headers=auth("dana"), json={"mode": "ceiling", "monthly_amount": "250"})
    assert r.status_code == 200, r.text
    trail.one("budget.update", PROF_B, DANA)  # tracking only -> a $250 ceiling

    trail.mark()
    assert client.delete(f"/professors/{prof}", headers=auth("dana")).status_code == 204
    trail.one("professor.remove", prof, DANA)


def test_credential_add_grant_and_revoke(client, trail, accept_any_secret):
    r = client.post("/credentials", headers=auth("dana"), json={
        "owner": "department", "provider": "openrouter", "label": "Audit check", "secret": "sk-or-v1-AUDIT"})
    assert r.status_code == 201, r.text
    cred = r.json()["id"]
    entry = trail.one("credential.add", cred, DANA)
    assert "sk-or-v1-AUDIT" not in str(entry.details)

    trail.mark()
    r = client.post(f"/credentials/{cred}/grants", headers=auth("dana"), json={"professor_id": str(PROF_B), "ceiling_usd": "50"})
    assert r.status_code == 201, r.text
    assert len(trail.new("credential.grant")) == 1 and trail.new("credential.grant")[0].actor_id == DANA

    trail.mark()
    assert client.delete(f"/credentials/{cred}", headers=auth("dana")).status_code == 204
    trail.one("credential.revoke", cred, DANA)


# ---------------------------------------------------------------- refused calls leave nothing
@pytest.mark.parametrize("who, method, path", [
    ("dana", "POST", "/keys/{key}/revoke"),  # department admin without the professor role
    ("rania", "POST", "/keys/{key}/revoke"),  # another professor
    ("sara", "POST", "/keys/{key}/revoke"),  # the key's own holder is not its professor
])
def test_a_refused_action_writes_no_audit_entry(client, trail, who, method, path):
    r = client.request(method, path.format(key=seed_id("res_sara_fyp1_key")), headers=auth(who))
    assert r.status_code in (403, 404)
    assert trail.new() == []


# ---------------------------------------------------------------- the checklist itself
DESIGN_LIST = {
    # design wording -> the action names that cover it
    "approval": {"access_request.approve", "escalation.approve"},
    "limit change": {"key.set_limit", "key.cap", "budget.update"},
    "key issue": {"key.issue"},
    "key revoke": {"key.revoke"},
    "pod stop": {"pod.stop"},
}


def test_every_design_item_is_covered_by_a_test_above():
    source = open(__file__, encoding="utf-8").read().split("# ---------------------------------------------------------------- the checklist itself")[0]
    for item, actions in DESIGN_LIST.items():
        for action in actions:
            assert f'"{action}"' in source, f"{item}: no test checks {action}"


def test_audit_entries_cannot_be_changed_afterwards(client, session, trail):
    """The trail is only worth something if it is append-only (enforced by a database trigger)."""
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    client.post(f"/groups/{FYP1}/top-ups", headers=auth("karim"), json={"amount": "1", "note": "x"})
    (entry,) = trail.new("ledger.adjustment")
    with pytest.raises(DBAPIError, match="append-only"):
        with session.begin_nested():
            session.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": entry.id})
