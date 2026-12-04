"""The department's weekly email (task 9): one per admin, every professor of the department and
nobody else's, the proposals waiting for the department. Seed data, a fake model, nothing sent."""
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.email import weekly as weekly_mod
from app.email.weekly import department_weekly
from app.insight.wiring import escalation_service
from app.models import Department, DepartmentAdmin, Notification, Professor, User
from tests.conftest import seed_id

DEPT, PROF_A, PROF_B = seed_id("dept"), seed_id("prof_a"), seed_id("prof_b")
FYP1, FYP2 = seed_id("fyp1"), seed_id("fyp2")
WEEK = date(2026, 11, 9)  # the seed has spend for both professors that week
QUIET = date(2026, 11, 30)
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
IN_WEEK = datetime(2026, 11, 11, 9, 0, tzinfo=timezone.utc)


class FakeLLM:
    def __init__(self, content="The department spent more than the week before.", error=None):
        self.content, self.error, self.calls = content, error, []

    def chat(self, messages, tools=None, cache_tag=""):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return {"content": self.content, "tool_calls": [], "usage": {"total_tokens": 70}}


@pytest.fixture(autouse=True)
def app_url(monkeypatch):
    monkeypatch.setattr(weekly_mod, "get_settings", lambda: SimpleNamespace(app_url="https://computewise.example.edu"))


def escalate(session, issue="Prof. Karim Nassar's teams are on course to pass his ceiling."):
    escalation_service(session).create(
        "escalate_to_department", str(PROF_A), f"ISSUE: {issue}\nEVIDENCE: y\nPROPOSED ACTION: Talk\nIF IGNORED: w",
        str(PROF_A), department_id=str(DEPT))


def test_the_full_email(session):
    session.add(Notification(group_id=FYP2, message="FYP Team 2 is at 80%.", created_at=IN_WEEK))
    escalation_service(session).create("propose_pod_stop", "pod-1", "ISSUE: idle\nEVIDENCE: y\nPROPOSED ACTION: z\nIF IGNORED: w",
                                       str(PROF_A), team_id=str(FYP1))
    escalate(session)
    session.flush()
    (email,) = department_weekly(session, DEPT, WEEK, llm=FakeLLM(), now=NOW)

    assert email.to == "dana.haddad@cs.example.edu" and email.user_id == seed_id("u_dana")
    assert email.subject == "ComputeWise: Computer Science's week, Nov 9 to Nov 15"
    text = email.text
    assert text.startswith("Hello Dana Haddad,") and "The department spent more than the week before." in text
    assert "Computer Science spend last week (Nov 9 to Nov 15): $99.00" in text  # the weekly report's total
    assert ("  - Prof. Karim Nassar: $61.80, no spend the week before (billed $61.80, own account $0.00); "
            "1 warning to his teams; 1 proposal waiting for him") in text
    assert "  - Prof. Rania Khoury: $37.20" in text
    assert ("Waiting for the department's decision (1):\n  - Raised to the department, Prof. Karim Nassar: "
            "Prof. Karim Nassar's teams are on course to pass his ceiling.") in text
    assert "Open the department dashboard: https://computewise.example.edu" in text
    assert "Written by AI" in email.html and "<th" in email.html


def test_one_email_per_admin(session):
    second = User(name="Deputy Head", email="deputy@cs.example.edu")
    session.add(second)
    session.flush()
    session.add(DepartmentAdmin(department_id=DEPT, user_id=second.id))
    session.flush()
    llm = FakeLLM()
    emails = department_weekly(session, DEPT, WEEK, llm=llm, now=NOW)
    assert [(x.to, x.text.splitlines()[0]) for x in emails] == [
        ("dana.haddad@cs.example.edu", "Hello Dana Haddad,"), ("deputy@cs.example.edu", "Hello Deputy Head,")]
    assert len(llm.calls) == 1  # one summary for the department, shared by its admins


def test_another_department_is_never_in_it(session):
    from app.core.crypto import encrypt
    from app.models import Group, LedgerEntry, LedgerType, OwnerType, Provider, ProviderCredential, ScopeType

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
                            credential_id=account.id, created_at=IN_WEEK))
    session.flush()
    (email,) = department_weekly(session, DEPT, WEEK, llm=FakeLLM(), now=NOW)
    assert "Physics" not in email.text and "$99.00" in email.text


def test_an_empty_week_gives_no_email_and_asks_no_model(session):
    llm = FakeLLM()
    assert department_weekly(session, DEPT, QUIET, llm=llm, now=NOW) == []
    assert llm.calls == []


def test_something_waiting_is_enough(session):
    escalate(session)
    (email,) = department_weekly(session, DEPT, QUIET, llm=FakeLLM(), now=NOW)
    assert "Waiting for the department's decision (1)" in email.text


def test_no_summary_when_the_model_fails(session):
    (email,) = department_weekly(session, DEPT, WEEK, llm=FakeLLM(error=TimeoutError()), now=NOW)
    assert "Written by AI" not in email.html and "$99.00" in email.text


def test_names_are_escaped_in_html(session):
    dana = session.get(User, seed_id("u_dana"))
    dana.name = "<b>Dana</b>"
    session.add(dana)
    session.flush()
    (email,) = department_weekly(session, DEPT, WEEK, llm=FakeLLM(), now=NOW)
    assert "<b>Dana</b>" not in email.html and "&lt;b&gt;Dana&lt;/b&gt;" in email.html


def test_unknown_department_or_no_admin(session):
    with pytest.raises(ValueError):
        department_weekly(session, PROF_A, WEEK, llm=FakeLLM(), now=NOW)
    lonely = Department(name="No Admin Yet")
    session.add(lonely)
    session.flush()
    assert department_weekly(session, lonely.id, WEEK, llm=FakeLLM(), now=NOW) == []


def test_the_department_email_asks_about_professors(session):
    (email,) = department_weekly(session, DEPT, WEEK, llm=FakeLLM(), now=NOW)
    assert "  - Why did Prof. Karim Nassar's teams spend more last week than the week before?" in email.text
    assert "  - Which professors are close to their budget ceiling?" in email.text
    assert "?ask=Which%20professors%20are%20close" in email.text

