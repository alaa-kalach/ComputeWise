"""Task 30: a platform admin enrolls a department and invites its first admin.

Seed: Nadim is the platform admin and holds no other role. Dana is the Computer Science admin.
"""

import pytest
from sqlmodel import select

from app.access import platform as platform_mod
from app.models import (
    AuditLog,
    Department,
    DepartmentAdmin,
    PlatformAdmin,
    Professor,
    ProviderCredential,
    User,
)
from app.models.base import OwnerType, Provider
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


@pytest.fixture(autouse=True)
def sign_in_links(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(platform_mod, "send_sign_in_link", lambda email: sent.append(email) or True)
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
    assert client.patch(f"/platform/departments/{dept}", headers=auth(who), json={"name": "Hacked"}).status_code == 403
    assert client.delete(f"/platform/departments/{dept}", headers=auth(who)).status_code == 403
    assert client.delete(f"/platform/departments/{dept}/admins/{seed_id('u_dana')}",
                         headers=auth(who)).status_code == 403
    assert client.post(f"/platform/departments/{dept}/admins/{seed_id('u_dana')}/invite",
                       headers=auth(who)).status_code == 403
    assert session.get(Department, seed_id("dept")).name == "Computer Science"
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


def test_an_admin_who_was_removed_and_is_added_again_gets_the_new_name(client, invites):
    first = create(client).json()
    dept, old = first["id"], first["admins"][0]
    client.post(f"/platform/departments/{dept}/admins", headers=as_nadim(),
                json={"email": "second@ee.example.edu", "name": "Second Admin"})
    assert client.delete(f"/platform/departments/{dept}/admins/{old['user_id']}", headers=as_nadim()).status_code == 204
    invites.clear()

    again = create(client, name="Mechanical Engineering", admin={"email": NEW_ADMIN["email"], "name": "Lynn I."})
    assert again.status_code == 201, again.text
    assert again.json()["admins"][0]["name"] == "Lynn I."  # not "Dr. Hala Mansour"
    assert again.json()["invited"] is True and invites == [NEW_ADMIN["email"]]


def test_an_admin_who_signed_in_and_lost_every_role_gets_the_new_name_without_an_invite(client, invites):
    first = create(client).json()
    dept, old = first["id"], first["admins"][0]
    client.post(f"/platform/departments/{dept}/admins", headers=as_nadim(),
                json={"email": "second@ee.example.edu", "name": "Second Admin"})
    assert client.get("/me", headers=as_new_admin()).status_code == 200  # he signs in once
    assert client.delete(f"/platform/departments/{dept}/admins/{old['user_id']}", headers=as_nadim()).status_code == 204
    invites.clear()

    again = create(client, name="Mechanical Engineering", admin={"email": NEW_ADMIN["email"], "name": "Lynn I."})
    assert again.status_code == 201, again.text
    assert again.json()["admins"][0]["name"] == "Lynn I."
    assert again.json()["invited"] is False and invites == []  # he already has a login


def test_an_admin_of_another_department_keeps_his_name(client):
    create(client)  # Dr. Hala Mansour runs Electrical Engineering
    again = create(client, name="Mechanical Engineering", admin={"email": NEW_ADMIN["email"], "name": "Lynn I."})
    assert again.status_code == 201
    assert again.json()["admins"][0]["name"] == "Dr. Hala Mansour"  # one person, one name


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


# ---------------------------------------------------------------- removing an admin
def add_deputy(client):
    r = client.post(f"/platform/departments/{seed_id('dept')}/admins", headers=as_nadim(),
                    json={"email": "deputy@cs.example.edu", "name": "Deputy"})
    assert r.status_code == 201
    return r.json()["user_id"]


def test_removing_an_admin_who_left(client, session):
    add_deputy(client)
    dept = seed_id("dept")
    r = client.delete(f"/platform/departments/{dept}/admins/{seed_id('u_dana')}", headers=as_nadim())
    assert r.status_code == 204, r.text
    emails = [a["email"] for a in client.get("/platform/departments", headers=as_nadim()).json()[0]["admins"]]
    assert emails == ["deputy@cs.example.edu"]
    # Dana loses the role at once; her user account stays
    me = client.get("/me", headers=auth("dana")).json()
    assert "department_admin" not in me["roles"] and me["department_ids"] == []
    assert client.get("/professors", headers=auth("dana")).json() == []  # sees no professors anymore
    assert session.get(User, seed_id("u_dana")) is not None
    log = session.exec(select(AuditLog).where(AuditLog.action == "department.remove_admin")).one()
    assert log.details["email"] == "dana.haddad@cs.example.edu"


def test_the_last_admin_cannot_be_removed(client, session):
    r = client.delete(f"/platform/departments/{seed_id('dept')}/admins/{seed_id('u_dana')}", headers=as_nadim())
    assert r.status_code == 409 and "only admin" in r.json()["detail"]
    assert session.get(DepartmentAdmin, (seed_id("dept"), seed_id("u_dana"))) is not None


def test_removing_someone_who_is_not_an_admin_is_404(client):
    add_deputy(client)
    r = client.delete(f"/platform/departments/{seed_id('dept')}/admins/{seed_id('u_karim')}", headers=as_nadim())
    assert r.status_code == 404


def test_removing_an_admin_of_an_unknown_department_is_404(client):
    r = client.delete(f"/platform/departments/00000000-0000-0000-0000-000000000000/admins/{seed_id('u_dana')}",
                      headers=as_nadim())
    assert r.status_code == 404


# ---------------------------------------------------------------- resending an invite
def resend(client, user_id, dept=None):
    return client.post(f"/platform/departments/{dept or seed_id('dept')}/admins/{user_id}/invite", headers=as_nadim())


def test_resending_the_invite_to_an_admin_who_never_signed_in(client, session, invites):
    deputy = add_deputy(client)
    invites.clear()
    r = resend(client, deputy)
    assert r.status_code == 200 and r.json()["email"] == "deputy@cs.example.edu"
    assert invites == ["deputy@cs.example.edu"]
    log = session.exec(select(AuditLog).where(AuditLog.action == "department.resend_invite")).one()
    assert log.details["sent"] is True


def test_when_supabase_refuses_a_second_invite_a_sign_in_link_goes_out(client, monkeypatch, sign_in_links):
    deputy = add_deputy(client)
    monkeypatch.setattr(platform_mod, "send_invite", lambda email: False)  # 422: account exists
    assert resend(client, deputy).status_code == 200
    assert sign_in_links == ["deputy@cs.example.edu"]


def test_when_no_email_can_be_sent_it_says_so(client, session, monkeypatch):
    deputy = add_deputy(client)
    monkeypatch.setattr(platform_mod, "send_invite", lambda email: False)
    monkeypatch.setattr(platform_mod, "send_sign_in_link", lambda email: False)
    r = resend(client, deputy)
    assert r.status_code == 502 and "couldn't be sent" in r.json()["detail"]
    log = session.exec(select(AuditLog).where(AuditLog.action == "department.resend_invite")).one()
    assert log.details["sent"] is False


def test_no_resend_for_an_admin_who_already_signed_in(client, invites):
    client.get("/me", headers=auth("dana"))  # links her login
    invites.clear()
    r = resend(client, seed_id("u_dana"))
    assert r.status_code == 409 and invites == []


def test_no_resend_for_someone_who_is_not_an_admin_there(client):
    assert resend(client, seed_id("u_karim")).status_code == 404
    assert resend(client, seed_id("u_dana"), dept="00000000-0000-0000-0000-000000000000").status_code == 404


# ---------------------------------------------------------------- renaming
def test_renaming_a_department(client, session):
    dept = str(seed_id("dept"))
    r = client.patch(f"/platform/departments/{dept}", headers=as_nadim(), json={"name": "  Computer   Engineering "})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Computer Engineering" and r.json()["professor_count"] == 2
    log = session.exec(select(AuditLog).where(AuditLog.action == "department.rename")).one()
    assert log.details["from"] == "Computer Science" and log.details["to"] == "Computer Engineering"
    # Dana still runs it: the id did not change, only the name
    assert client.get("/me", headers=auth("dana")).json()["department_ids"] == [dept]


def test_renaming_to_the_same_name_changes_nothing(client, session):
    dept = str(seed_id("dept"))
    r = client.patch(f"/platform/departments/{dept}", headers=as_nadim(), json={"name": "Computer Science"})
    assert r.status_code == 200
    assert session.exec(select(AuditLog).where(AuditLog.action == "department.rename")).first() is None


def test_changing_only_the_case_is_allowed(client):
    dept = str(seed_id("dept"))
    r = client.patch(f"/platform/departments/{dept}", headers=as_nadim(), json={"name": "computer science"})
    assert r.status_code == 200 and r.json()["name"] == "computer science"


def test_renaming_to_another_departments_name_is_409(client):
    other = create(client).json()["id"]
    r = client.patch(f"/platform/departments/{other}", headers=as_nadim(), json={"name": "COMPUTER SCIENCE"})
    assert r.status_code == 409


@pytest.mark.parametrize("body", [{"name": ""}, {"name": "   "}, {}, {"name": "EE", "admin": NEW_ADMIN}])
def test_bad_rename_is_422(client, body):
    assert client.patch(f"/platform/departments/{seed_id('dept')}", headers=as_nadim(), json=body).status_code == 422


# ---------------------------------------------------------------- deleting
def test_an_empty_department_can_be_deleted(client, session):
    dept = create(client).json()
    assert dept["deletable"] is True
    r = client.delete(f"/platform/departments/{dept['id']}", headers=as_nadim())
    assert r.status_code == 204, r.text
    assert [d["name"] for d in client.get("/platform/departments", headers=as_nadim()).json()] == ["Computer Science"]
    # the admin's user account stays; he just isn't an admin of anything anymore
    user = session.exec(select(User).where(User.email == NEW_ADMIN["email"])).one()
    assert session.exec(select(DepartmentAdmin).where(DepartmentAdmin.user_id == user.id)).first() is None
    me = client.get("/me", headers=as_new_admin()).json()
    assert "department_admin" not in me["roles"] and me["department_ids"] == []
    log = session.exec(select(AuditLog).where(AuditLog.action == "department.delete")).one()
    assert log.details["name"] == "Electrical Engineering"


def test_a_department_with_professors_cannot_be_deleted(client, session):
    depts = client.get("/platform/departments", headers=as_nadim()).json()
    assert depts[0]["deletable"] is False
    r = client.delete(f"/platform/departments/{seed_id('dept')}", headers=as_nadim())
    assert r.status_code == 409 and "professors" in r.json()["detail"]
    assert session.get(Department, seed_id("dept")) is not None


def test_a_removed_professor_still_blocks_deleting(client, session):
    dept = create(client).json()["id"]
    r = client.post("/professors", headers=as_new_admin(), json={"email": "prof@ee.example.edu", "name": "Prof. EE"})
    assert r.status_code == 201
    assert client.delete(f"/professors/{r.json()['id']}", headers=as_new_admin()).status_code in (200, 204)
    listed = {d["id"]: d for d in client.get("/platform/departments", headers=as_nadim()).json()}
    assert listed[dept]["professor_count"] == 0 and listed[dept]["deletable"] is False
    assert client.delete(f"/platform/departments/{dept}", headers=as_nadim()).status_code == 409


def test_a_department_with_its_own_account_cannot_be_deleted(client, session):
    dept = create(client).json()["id"]
    session.add(ProviderCredential(owner_type=OwnerType.department, owner_id=dept, provider=Provider.openrouter,
                                   secret_encrypted="x", label="EE OpenRouter"))
    session.commit()
    r = client.delete(f"/platform/departments/{dept}", headers=as_nadim())
    assert r.status_code == 409 and "accounts" in r.json()["detail"]


def test_deleting_an_unknown_department_is_404(client):
    r = client.delete("/platform/departments/00000000-0000-0000-0000-000000000000", headers=as_nadim())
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