"""Deleting a team archives it (the ledger is append-only, D8). Refused while it has keys or
pods that can spend; otherwise its unspent money goes back to the professor, its members,
budgets, waiting requests and proposals end, and it disappears from every list."""

from decimal import Decimal

import pytest
from sqlmodel import select

from app.access import groups as groups_mod
from app.models import (
    AccessRequest, AuditLog, BudgetPolicy, Escalation, Group, GroupMember, LedgerEntry, LedgerType,
)
from tests.conftest import auth, seed_id

FYP1, LAB = seed_id("fyp1"), seed_id("research_lab")
PROF_A = seed_id("prof_a")


@pytest.fixture(autouse=True)
def no_invites(monkeypatch):
    monkeypatch.setattr(groups_mod, "send_invite", lambda email: True)


def summary(client) -> dict:
    return client.get("/budget/summary", headers=auth("karim")).json()


def new_funded_team(client, name="Temp Team") -> str:
    gid = client.post("/groups", headers=auth("karim"), json={"name": name}).json()["id"]
    r = client.put(f"/groups/{gid}/budget-policy", headers=auth("karim"),
                   json={"monthly_amount": "50", "rollover": True})
    assert r.status_code == 200, r.text
    assert client.post(f"/groups/{gid}/members", headers=auth("karim"),
                       json={"email": "sara.mansour@students.example.edu"}).status_code == 201
    return gid


def test_a_team_with_live_keys_or_pods_cant_be_deleted(client, session):
    r = client.delete(f"/groups/{FYP1}", headers=auth("karim"))
    assert r.status_code == 409
    assert "Disable its keys and terminate its pods first" in r.json()["detail"]
    assert session.get(Group, FYP1).archived_at is None


def test_deleting_returns_the_money_and_ends_everything(client, session):
    before = summary(client)
    gid = new_funded_team(client)
    assert Decimal(summary(client)["unallocated"]) == Decimal(before["unallocated"]) - 50
    req = client.post("/access-requests", headers=auth("sara"), json={"group_id": gid, "provider": "openrouter"})
    assert req.status_code == 201, req.text

    assert client.delete(f"/groups/{gid}", headers=auth("karim")).status_code == 204
    session.expire_all()

    # The $50 is his to give again; the ledger only gained a line.
    assert summary(client)["unallocated"] == before["unallocated"]
    lines = session.exec(select(LedgerEntry).where(LedgerEntry.group_id == gid)).all()
    assert [(e.type, e.amount) for e in lines] == [
        (LedgerType.allocation, Decimal("50.0000")), (LedgerType.adjustment, Decimal("-50.0000")),
    ]
    # Gone from the lists and from every action; the row stays for the history.
    assert gid not in [g["id"] for g in client.get("/groups", headers=auth("karim")).json()]
    assert client.get(f"/groups/{gid}", headers=auth("karim")).status_code == 404
    assert client.delete(f"/groups/{gid}", headers=auth("karim")).status_code == 404
    assert session.get(Group, gid).archived_at is not None
    # Members, budgets and the waiting request end.
    assert session.exec(select(GroupMember).where(GroupMember.group_id == gid)).all() == []
    assert session.exec(select(BudgetPolicy).where(BudgetPolicy.group_id == gid)).all() == []
    assert session.exec(select(BudgetPolicy).where(BudgetPolicy.scope_id == gid)).all() == []
    request = session.get(AccessRequest, req.json()["id"])
    assert request.status.value == "rejected" and request.reason == "The team was deleted"
    assert gid not in [m["group_id"] for m in client.get("/me", headers=auth("sara")).json()["memberships"]]
    audit = session.exec(select(AuditLog).where(AuditLog.action == "group.delete")).one()
    assert audit.details["name"] == "Temp Team" and audit.details["members_removed"] == 1


def test_its_name_can_be_used_again(client):
    gid = new_funded_team(client, "Reused")
    assert client.delete(f"/groups/{gid}", headers=auth("karim")).status_code == 204
    assert client.post("/groups", headers=auth("karim"), json={"name": "reused"}).status_code == 201


def test_pending_proposals_about_it_end(client, session):
    gid = new_funded_team(client)
    session.add(Escalation(kind="propose_budget_move", target=f"{FYP1}->{gid}", reason="r",
                           recipient_type="professor", recipient_id=PROF_A, group_id=None, payload={}))
    session.commit()
    assert client.delete(f"/groups/{gid}", headers=auth("karim")).status_code == 204
    session.expire_all()
    e = session.exec(select(Escalation).where(Escalation.target == f"{FYP1}->{gid}")).one()
    assert e.status == "rejected" and e.note == "The team was deleted"


@pytest.mark.parametrize("who, code", [("rania", 404), ("dana", 403), ("sara", 403)])
def test_only_its_professor_deletes_a_team(client, who, code):
    gid = new_funded_team(client)
    assert client.delete(f"/groups/{gid}", headers=auth(who)).status_code == code


def test_the_new_month_gives_a_deleted_team_nothing(client, session):
    from datetime import datetime, timezone

    from app.jobs.rollover import run_new_month

    gid = new_funded_team(client)
    assert client.delete(f"/groups/{gid}", headers=auth("karim")).status_code == 204
    run_new_month(session, now=datetime(2099, 1, 1, tzinfo=timezone.utc))
    session.expire_all()
    later = session.exec(select(LedgerEntry).where(LedgerEntry.group_id == gid, LedgerEntry.period == "2099-01")).all()
    assert later == []


def test_the_delete_shows_in_recent_activity(client):
    gid = new_funded_team(client, "Short-lived")
    assert client.delete(f"/groups/{gid}", headers=auth("karim")).status_code == 204
    items = client.get("/activity", headers=auth("karim"), params={"days": 1}).json()
    assert items[0]["text"].startswith("Deleted the team") and items[0]["team_name"] == "Short-lived"
