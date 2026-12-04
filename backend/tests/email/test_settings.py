"""GET/PUT /me/email-settings (task 10): each person turns his own weekly email on or off."""
from sqlmodel import select

from app.email.settings import opted_out
from app.models import AuditLog, EmailOptOut
from tests.conftest import auth, seed_id

KARIM, DANA = seed_id("u_karim"), seed_id("u_dana")


def settings(client, who):
    return client.get("/me/email-settings", headers=auth(who)).json()


def put(client, who, **body):
    return client.put("/me/email-settings", headers=auth(who), json=body)


def audits(session):
    return session.exec(select(AuditLog).where(AuditLog.action == "email_settings.update")).all()


def test_each_person_sees_only_his_own_emails(client):
    assert settings(client, "karim") == {"weekly_professor": True, "weekly_department": None}
    assert settings(client, "dana") == {"weekly_professor": None, "weekly_department": True}
    assert settings(client, "omar") == {"weekly_professor": None, "weekly_department": None}


def test_turn_off_and_back_on(client, session):
    r = put(client, "karim", weekly_professor=False)
    assert r.status_code == 200 and r.json()["weekly_professor"] is False
    assert opted_out(session, KARIM, "weekly_professor")
    (entry,) = audits(session)
    assert entry.details["changed"] == {"weekly_professor": False} and entry.details["from"] == "dashboard"

    assert put(client, "karim", weekly_professor=True).json()["weekly_professor"] is True
    assert not opted_out(session, KARIM, "weekly_professor")
    assert session.exec(select(EmailOptOut)).all() == []
    assert len(audits(session)) == 2


def test_the_same_choice_twice_changes_nothing(client, session):
    put(client, "dana", weekly_department=False)
    put(client, "dana", weekly_department=False)
    assert len(audits(session)) == 1 and opted_out(session, DANA, "weekly_department")


def test_only_dana_is_opted_out_not_the_others(client, session):
    put(client, "dana", weekly_department=False)
    assert not opted_out(session, KARIM, "weekly_professor")
    assert settings(client, "karim")["weekly_professor"] is True


def test_an_email_that_is_not_yours_is_refused(client, session):
    assert put(client, "karim", weekly_department=False).status_code == 403
    assert put(client, "omar", weekly_professor=False).status_code == 403
    assert session.exec(select(EmailOptOut)).all() == [] and audits(session) == []


def test_needs_a_login(client):
    assert client.get("/me/email-settings").status_code == 401
