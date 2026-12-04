"""POST /jobs/weekly-email (task 8): the secret, one email per professor per week, a failed
send can be sent again, and dry_run sends nothing. The model and the SMTP send are replaced."""
from datetime import datetime, timezone

import pytest
from sqlmodel import select

import app.agent.llm as llm_mod
from app.core.config import get_settings
from app.email import log as log_mod
from app.email.sender import SendResult
from app.models import EmailLog, Professor
from tests.conftest import seed_id

SECRET = "test-job-secret"
PROF_A = str(seed_id("prof_a"))
KARIM = "karim.nassar@cs.example.edu"


class FakeLLM:
    def __init__(self, **kwargs):
        pass

    def chat(self, messages, tools=None, cache_tag=""):
        return {"content": "Your teams spent more than the week before.", "tool_calls": [], "usage": {"total_tokens": 50}}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(get_settings(), "job_secret", SECRET)
    monkeypatch.setattr(llm_mod, "LLM", FakeLLM)


@pytest.fixture
def outbox(monkeypatch):
    """Every email 'sent', and the result each send gives (ok by default)."""
    box = {"sent": [], "result": SendResult(ok=True, attempts=1)}

    def send(to, subject, text, html=None):
        box["sent"].append({"to": to, "subject": subject, "text": text, "html": html})
        return box["result"]

    monkeypatch.setattr(log_mod, "send_email", send)
    return box


def post(client, **body):
    return client.post("/jobs/weekly-email", headers={"X-Job-Secret": SECRET}, json={"professor_id": PROF_A, **body})


def logged(session):
    return session.exec(select(EmailLog).where(EmailLog.kind == "weekly_professor")).all()


def test_needs_the_job_secret(client, outbox):
    assert client.post("/jobs/weekly-email", json={"professor_id": PROF_A}).status_code == 401
    assert client.post("/jobs/weekly-email", headers={"X-Job-Secret": "wrong"},
                       json={"professor_id": PROF_A}).status_code == 401
    assert outbox["sent"] == []


def test_sends_last_weeks_email_once(client, session, outbox):
    # The test clock is Fri 2026-11-20: the last full week starts Mon 2026-11-09.
    r = post(client)
    assert r.status_code == 200
    out = r.json()
    assert out["status"] == "sent" and out["week_start"] == "2026-11-09" and out["attempts"] == 1
    (mail,) = outbox["sent"]
    assert mail["to"] == KARIM and mail["subject"] == "ComputeWise: your teams' week, Nov 9 to Nov 15"
    assert "Your teams spent more than the week before." in mail["text"] and mail["html"]
    (row,) = logged(session)
    assert (row.status, row.to_email, row.user_id) == ("sent", KARIM, seed_id("u_karim"))

    again = post(client)  # pg_cron fired twice, or someone re-ran it
    assert again.json()["status"] == "already_sent" and len(outbox["sent"]) == 1 and len(logged(session)) == 1


def test_a_failed_send_is_logged_and_can_be_sent_again(client, session, outbox):
    outbox["result"] = SendResult(ok=False, attempts=3, error="the mail server closed the connection")
    out = post(client).json()
    assert out["status"] == "failed" and out["error"] == "the mail server closed the connection"

    outbox["result"] = SendResult(ok=True, attempts=1)
    assert post(client).json()["status"] == "sent"
    assert [r.status for r in logged(session)] == ["failed", "sent"]


def test_dry_run_sends_and_logs_nothing(client, session, outbox):
    out = post(client, dry_run=True).json()
    assert out["status"] == "preview" and out["text"].startswith("Hello Prof. Karim Nassar,")
    assert outbox["sent"] == [] and logged(session) == []


def test_nothing_to_report_sends_nothing(client, session, outbox):
    out = post(client, week_start="2026-10-19").json()  # over, and no spend that week or the one before
    assert out["status"] == "nothing_to_report" and outbox["sent"] == [] and logged(session) == []


def test_bad_requests(client, session, outbox):
    assert post(client, week_start="2026-11-10").status_code == 422  # not a Monday
    assert post(client, week_start="2026-11-16").status_code == 422  # the clock's own week: not over yet
    assert client.post("/jobs/weekly-email", headers={"X-Job-Secret": SECRET},
                       json={"professor_id": str(seed_id("dept"))}).status_code == 404
    prof = session.get(Professor, seed_id("prof_a"))
    prof.removed_at = datetime(2026, 11, 15, tzinfo=timezone.utc)
    session.add(prof)
    session.commit()
    assert post(client).status_code == 404  # a removed professor gets no email
    assert outbox["sent"] == []


def test_an_opted_out_professor_gets_nothing_and_no_model_call(client, session, outbox, monkeypatch):
    from app.email.settings import set_email

    calls = []

    class CountingLLM(FakeLLM):
        def chat(self, messages, tools=None, cache_tag=""):
            calls.append(1)
            return super().chat(messages, tools, cache_tag)

    monkeypatch.setattr(llm_mod, "LLM", CountingLLM)
    set_email(session, seed_id("u_karim"), "weekly_professor", False)
    session.commit()
    out = post(client).json()
    assert out["status"] == "opted_out" and outbox["sent"] == [] and logged(session) == [] and calls == []

    set_email(session, seed_id("u_karim"), "weekly_professor", True)  # back on: sent again
    session.commit()
    assert post(client).json()["status"] == "sent" and len(outbox["sent"]) == 1 and calls == [1]
