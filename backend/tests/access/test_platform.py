"""Task 30: a platform admin enrolls a department and invites its first admin.

Seed: Nadim is the platform admin and holds no other role. Dana is the Computer Science admin.
"""

import pytest
from sqlmodel import select

from app.access import platform as platform_mod
from app.models import AuditLog, Department, DepartmentAdmin, PlatformAdmin, User
from scripts.platform_admin import make_platform_admin
from tests.conftest import auth, make_token, seed_id

NADIM = "nadim.saleh@platform.example.edu"
NEW_ADMIN = {"email": "head@ee.example.edu", "name": "Dr. Hala Mansour"}


def as_nadim():
    return {"Authorization": f"Bearer {make_token(NADIM)}"}


def as_new_admin():
    return {"Authorization": f"Bearer {make_token(NEW_ADMIN['email'])}"}


@pytest.fixture(autouse=True)
def invites(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(platform_mod, "send_invite", lambda email: sent.append(email) or True)
    return sent


def create(client, name="Electrical Engineering", admin=NEW_ADMIN, headers=None):
    return client.post("/platform/departments", headers=headers or as_nadim(), json={"name": name, "admin": admin})


# ---------------------------------------------------------------- the platform admin's role
def test_nadim_is_only_a_platform_admin(client):
    me = client.get("/me", headers=as_nadim()).json()
    assert me["roles"] == ["platform_admin"] and me["role"] == "platform_admin"
    assert me["department_ids"] == []


def test_he_sees_departments_but_none_of_their_data(client):
    depts = client.get("/platform/departments", headers=as_nadim()).json()
    assert [d["name"] for d in depts] == ["Computer Science"]
    assert depts[0]["professor_count"] == 2
    assert [a["email"] for a in depts[0]["admins"]] == ["dana.haddad@cs.example.edu"]
    # ...but no professors, groups, budgets, pods, keys or billing
    assert client.get("/professors", headers=as_nadim()).json() == []
    assert client.get("/groups", headers=as_nadim()).json() == []
    assert client.get("/pods", headers=as_nadim()).json() == []
    assert client.get("/keys", headers=as_nadim()).json() == []
    assert client.get(f"/groups/{seed_id('fyp1')}", headers=as_nadim()).status_code == 404
    assert client.get("/reports/billing?period=2026-11", headers=as_nadim()).status_code == 403
    assert client.post("/professors", headers=as_nadim(),
                       json={"email": "x@cs.example.edu", "name": "X"}).status_code == 403


@pytest.mark.parametrize("who", ["dana", "karim", "sara"])
def test_nobody_else_can_use_the_platform_endpoints(client, session, who):
    dept = str(seed_id("dept"))
    assert client.get("/platform/departments", headers=auth(who)).status_code == 403
    assert create(client, headers=auth(who)).status_code == 403
    assert client.post(f"/platform/departments/{dept}/admins", headers=auth(who), json=NEW_ADMIN).status_code == 403
    assert session.exec(select(Department).where(Department.name == "Electrical Engineering")).first() is None


def test_not_signed_in_is_401(client):
    assert client.get("/platform/departments").status_code == 401


# ---------------------------------------------------------------- creating a department
def test_creating_a_department_invites_its_first_admin(client, session, invites):
    r = create(client)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["name"] == "Electrical Engineering" and body["invited"] is True
    assert [a["email"] for a in body["admins"]] == [NEW_ADMIN["email"]]
    assert body["admins"][0]["signed_in"] is False and body["professor_count"] == 0
    assert invites == [NEW_ADMIN["email"]]
    actions = {a.action for a in session.exec(select(AuditLog).where(AuditLog.target_id == body["id"])).all()}
    assert actions == {"department.create", "department.add_admin"}


def test_the_new_admin_signs_in_to_his_own_empty_department(client):
    dept = create(client).json()["id"]
    me = client.get("/me", headers=as_new_admin()).json()
    assert me["roles"] == ["department_admin"] and me["department_ids"] == [dept]
    # he manages his department, not Computer Science
    assert client.get("/professors", headers=as_new_admin()).json() == []
    assert client.get("/groups", headers=as_new_admin()).json() == []
    r = client.post("/professors", headers=as_new_admin(), json={"email": "prof@ee.example.edu", "name": "Prof. EE"})
    assert r.status_code == 201 and r.json()["department_id"] == dept
    assert client.put(f"/professors/{seed_id('prof_a')}/budget-setting", headers=as_new_admin(),
                      json={"mode": "tracking"}).status_code == 404


def test_an_existing_person_can_be_made_an_admin(client, invites):
    """Karim (a professor in CS) runs a new department too. He has an account, but in the seed he
    has never signed in, so he still gets an invite."""
    r = create(client, admin={"email": "karim.nassar@cs.example.edu", "name": "ignored"})
    assert r.status_code == 201
    assert r.json()["admins"][0]["name"] == "Prof. Karim Nassar"


def test_someone_who_already_signed_in_gets_no_invite(client, invites):
    client.get("/me", headers=auth("karim"))  # links his login
    r = create(client, admin={"email": "karim.nassar@cs.example.edu", "name": "Karim"})
    assert r.status_code == 201 and r.json()["invited"] is False and invites == []


@pytest.mark.parametrize("name", ["Computer Science", "computer science", "  Computer   Science "])
def test_a_department_name_is_unique(client, name):
    assert create(client, name=name).status_code == 409


@pytest.mark.parametrize("body", [
    {"name": "", "admin": NEW_ADMIN},
    {"name": "EE", "admin": {"email": "not-an-email", "name": "X"}},
    {"name": "EE", "admin": {"email": "a@b.co", "name": "  "}},
    {"name": "EE"},
    {"name": "EE", "admin": NEW_ADMIN, "budget": 1000},  # unknown fields are refused
])
def test_bad_input_is_422(client, body):
    assert client.post("/platform/departments", headers=as_nadim(), json=body).status_code == 422


# ---------------------------------------------------------------- another admin
def test_adding_a_second_admin(client, session):
    dept = str(seed_id("dept"))
    r = client.post(f"/platform/departments/{dept}/admins", headers=as_nadim(),
                    json={"email": "deputy@cs.example.edu", "name": "Deputy"})
    assert r.status_code == 201 and r.json()["invited"] is True
    emails = {a["email"] for a in client.get("/platform/departments", headers=as_nadim()).json()[0]["admins"]}
    assert emails == {"dana.haddad@cs.example.edu", "deputy@cs.example.edu"}


def test_adding_the_same_admin_twice_is_409(client):
    dept = str(seed_id("dept"))
    r = client.post(f"/platform/departments/{dept}/admins", headers=as_nadim(),
                    json={"email": "dana.haddad@cs.example.edu", "name": "Dana"})
    assert r.status_code == 409


def test_unknown_department_is_404(client):
    r = client.post("/platform/departments/00000000-0000-0000-0000-000000000000/admins",
                    headers=as_nadim(), json=NEW_ADMIN)
    assert r.status_code == 404


# ---------------------------------------------------------------- the command that makes one
def test_the_command_makes_a_platform_admin_once(session, monkeypatch):
    monkeypatch.setattr("scripts.platform_admin.send_invite", lambda email: True)
    user, added, invited = make_platform_admin(session, " New.Owner@Example.edu ", "New Owner")
    assert added and invited and user.email == "new.owner@example.edu"
    assert session.get(PlatformAdmin, user.id) is not None
    _, added_again, _ = make_platform_admin(session, "new.owner@example.edu")
    assert not added_again
    assert len(session.exec(select(User).where(User.email == "new.owner@example.edu")).all()) == 1


def test_there_is_no_endpoint_that_makes_a_platform_admin(client):
    paths = set(client.app.openapi()["paths"])
    assert not any("platform-admin" in p or "platform_admin" in p for p in paths)
    assert all(not p.startswith("/platform") or p.startswith("/platform/departments") for p in paths)


def test_dana_is_still_only_a_department_admin(session):
    assert session.get(PlatformAdmin, seed_id("u_dana")) is None
    assert session.get(DepartmentAdmin, (seed_id("dept"), seed_id("u_dana"))) is not None