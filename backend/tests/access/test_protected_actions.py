"""Task 26: blocked actions stay blocked, and the right person can still do them.

For each protected action, the wrong people try first: each is refused (404 outside their scope,
403 inside it without the right role) and nothing changes. Then the group's own professor (or
the student himself, for his own pod) does the same thing, and it works.
test_authorization_matrix.py covers many more refused calls; this file adds the other half.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlmodel import select

from app.access import pods as pods_mod
from app.adapters.mock import WORLD
from app.models import (
    AccessRequest,
    AuditLog,
    BudgetPolicy,
    Escalation,
    GroupMember,
    IssuedResource,
    LedgerEntry,
    MemberStatus,
    RequestStatus,
    ResourceStatus,
    ScopeType,
)
from tests.access.test_authorization_matrix import (  # noqa: F401  (fixtures)
    _call,
    _signed_in,
    ids,
    mock_providers,
    snapshot,
)
from tests.conftest import auth, seed_id


@pytest.fixture
def omars_pod(client, fresh_sync, ids):
    """A pod Omar launches in FYP Team 1 on the mock provider, so stopping it really works."""
    WORLD.reset()
    pods_mod._gpu_cache.clear()
    r = client.post("/pods", headers=auth("omar"),
                    json={"group_id": ids["fyp1"], "gpu_type_id": "RTX A4000", "cloud": "community"})
    assert r.status_code == 201, r.text
    ids["new_pod"] = r.json()["id"]
    yield ids["new_pod"]
    WORLD.reset()


def refused(client, session, ids, attempts, method, path, body=None):
    """Every (who, status) in attempts is refused with that status and changes nothing."""
    for who, code in attempts:
        _signed_in(client, who)
        before = snapshot(session)
        r = _call(client, ids, who, method, path, body)
        assert r.status_code == code, f"{who} {method} {path}: {r.status_code} {r.text[:120]}"
        assert snapshot(session) == before, f"{who}'s refused call changed something"


def allowed(client, ids, who, method, path, body=None):
    r = _call(client, ids, who, method, path, body)
    assert r.status_code in (200, 201, 204), f"{who} {method} {path}: {r.status_code} {r.text[:200]}"
    return r


def audited(session, action) -> bool:
    return session.exec(select(AuditLog).where(AuditLog.action == action)).first() is not None


def test_approving_access(client, session, ids):
    path = "/access-requests/{req_fyp2}/approve"
    refused(client, session, ids, [("jad", 403), ("sara", 404), ("rania", 404), ("dana", 403)], "POST", path)
    allowed(client, ids, "karim", "POST", path)
    session.expire_all()
    assert session.get(AccessRequest, ids["req_fyp2"]).status == RequestStatus.approved
    assert audited(session, "access_request.approve")


def test_setting_a_team_budget(client, session, ids):
    path, body = "/groups/{fyp1}/budget-policy", {"monthly_amount": "75", "rollover": True}
    refused(client, session, ids, [("sara", 403), ("dana", 403), ("rania", 404)], "PUT", path, body)
    allowed(client, ids, "karim", "PUT", path, body)
    session.expire_all()
    policy = session.exec(select(BudgetPolicy).where(
        BudgetPolicy.scope_type == ScopeType.group, BudgetPolicy.scope_id == seed_id("fyp1"))).one()
    assert policy.monthly_amount == Decimal("75")


def test_topping_up_a_team(client, session, ids):
    path, body = "/groups/{fyp1}/top-ups", {"amount": "5", "note": "demo week"}
    refused(client, session, ids, [("sara", 403), ("omar", 403), ("dana", 403), ("rania", 404)], "POST", path, body)
    before = len(session.exec(select(LedgerEntry).where(LedgerEntry.group_id == seed_id("fyp1"))).all())
    allowed(client, ids, "karim", "POST", path, body)
    session.expire_all()
    after = session.exec(select(LedgerEntry).where(LedgerEntry.group_id == seed_id("fyp1"))).all()
    assert len(after) == before + 1 and after and any(e.note == "demo week" for e in after)


def test_stopping_a_pod(client, session, ids, omars_pod):
    path = "/pods/{new_pod}/stop"
    refused(client, session, ids, [("sara", 404), ("jad", 404), ("rania", 404), ("dana", 403)], "POST", path)
    allowed(client, ids, "karim", "POST", path)
    session.expire_all()
    assert session.get(IssuedResource, omars_pod).status == ResourceStatus.stopped
    assert audited(session, "pod.stop")


def test_a_student_stops_his_own_pod(client, session, ids, omars_pod):
    allowed(client, ids, "omar", "POST", "/pods/{new_pod}/stop")
    session.expire_all()
    assert session.get(IssuedResource, omars_pod).status == ResourceStatus.stopped


def test_revoking_a_key(client, session, ids):
    path = "/keys/{sara_fyp1_key}/revoke"
    refused(client, session, ids, [("sara", 403), ("omar", 404), ("rania", 404), ("dana", 403)], "POST", path)
    allowed(client, ids, "karim", "POST", path)
    session.expire_all()
    assert session.get(IssuedResource, ids["sara_fyp1_key"]).status == ResourceStatus.disabled


def test_suspending_a_member(client, session, ids):
    path, body = "/groups/{fyp1}/members/{omar}", {"status": "suspended"}
    refused(client, session, ids, [("sara", 403), ("dana", 403), ("rania", 404)], "PATCH", path, body)
    allowed(client, ids, "karim", "PATCH", path, body)
    session.expire_all()
    member = session.get(GroupMember, (seed_id("fyp1"), seed_id("u_omar")))
    assert member.status == MemberStatus.suspended


def test_approving_an_escalation(client, session, ids):
    path = "/escalations/{esc_lab}/approve"
    refused(client, session, ids, [("karim", 404), ("jad", 404), ("dana", 403), ("maya", 403)], "POST", path)
    allowed(client, ids, "rania", "POST", path)
    session.expire_all()
    assert session.get(Escalation, ids["esc_lab"]).status != "pending"