"""POST /jobs/weekly-email for a department (task 9): one email per admin, never twice, a failed
one can be sent again. The model and the SMTP send are replaced."""
import pytest
from sqlmodel import select

from app.models import DepartmentAdmin, EmailLog, User
from app.email.sender import SendResult
from tests.conftest import seed_id
from tests.email.test_weekly_job import SECRET, outbox, setup  # noqa: F401  (fixtures)

DEPT = str(seed_id("dept"))


def post(client, **body):
    return client.post("/jobs/weekly-email", headers={"X-Job-Secret": SECRET}, json={"department_id": DEPT, **body})


def logged(session):
    return session.exec(select(EmailLog).where(EmailLog.kind == "weekly_department")).all()


@pytest.fixture
def deputy(session):
    user = User(name="Deputy Head", email="deputy@cs.example.edu")
    session.add(user)
    session.flush()
    session.add(DepartmentAdmin(department_id=seed_id("dept"), user_id=user.id))
    session.commit()
    return user


def test_each_admin_gets_it_once(client, session, outbox, deputy):
    out = post(client).json()
    assert out["status"] == "sent" and out["week_start"] == "2026-11-09"
    assert out["subject"] == "ComputeWise: Computer Science's week, Nov 9 to Nov 15"
    assert [e["status"] for e in out["emails"]] == ["sent", "sent"]
    assert sorted(m["to"] for m in outbox["sent"]) == ["dana.haddad@cs.example.edu", "deputy@cs.example.edu"]
    assert len(logged(session)) == 2

    again = post(client).json()
    assert again["status"] == "already_sent" and len(outbox["sent"]) == 2 and len(logged(session)) == 2


def test_only_the_failed_one_is_sent_again(client, session, outbox, deputy, monkeypatch):
    import app.email.log as log_mod

    # Dana's send works, the deputy's fails once, then works
    results = iter([SendResult(ok=True, attempts=1),
                    SendResult(ok=False, attempts=3, error="the mail server closed the connection")])
    sent = []

    def send(to, subject, text, html=None):
        sent.append(to)
        return next(results, SendResult(ok=True, attempts=1))

    monkeypatch.setattr(log_mod, "send_email", send)
    out = post(client).json()
    assert out["status"] == "failed" and out["error"] == "the mail server closed the connection"
    retry = post(client).json()
    assert [e["status"] for e in retry["emails"]] == ["already_sent", "sent"] and retry["status"] == "sent"
    assert sent == ["dana.haddad@cs.example.edu", "deputy@cs.example.edu", "deputy@cs.example.edu"]


def test_dry_run_and_nothing_to_report(client, session, outbox):
    preview = post(client, dry_run=True).json()
    assert preview["status"] == "preview" and preview["text"].startswith("Hello Dana Haddad,")
    assert post(client, week_start="2026-10-19").json()["status"] == "nothing_to_report"
    assert outbox["sent"] == [] and logged(session) == []


def test_bad_requests(client, outbox):
    both = {"professor_id": str(seed_id("prof_a")), "department_id": DEPT}
    assert client.post("/jobs/weekly-email", headers={"X-Job-Secret": SECRET}, json=both).status_code == 422
    assert client.post("/jobs/weekly-email", headers={"X-Job-Secret": SECRET}, json={}).status_code == 422
    assert client.post("/jobs/weekly-email", headers={"X-Job-Secret": SECRET},
                       json={"department_id": str(seed_id("prof_a"))}).status_code == 404
    assert client.post("/jobs/weekly-email", json={"department_id": DEPT}).status_code == 401
    assert outbox["sent"] == []


def test_only_the_admin_who_opted_out_is_skipped(client, session, outbox, deputy):
    from app.email.settings import set_email

    set_email(session, seed_id("u_dana"), "weekly_department", False)
    session.commit()
    out = post(client).json()
    assert out["status"] == "sent" and sorted(e["status"] for e in out["emails"]) == ["opted_out", "sent"]
    assert [m["to"] for m in outbox["sent"]] == ["deputy@cs.example.edu"]


def test_nobody_wants_it(client, session, outbox, deputy):
    from app.email.settings import set_email

    for user in (seed_id("u_dana"), deputy.id):
        set_email(session, user, "weekly_department", False)
    session.commit()
    out = post(client).json()
    assert out["status"] == "opted_out" and [e["status"] for e in out["emails"]] == ["opted_out", "opted_out"]
    assert outbox["sent"] == [] and logged(session) == []
