"""The unsubscribe link (task 10): signed for one person and one email, checked by the server,
no login needed, and in every weekly email."""
from datetime import date, datetime, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from sqlmodel import select

from app.email import unsubscribe as unsub_mod
from app.email import weekly as weekly_mod
from app.email.settings import opted_out
from app.email.unsubscribe import sign, unsubscribe_link
from app.email.weekly import department_weekly, professor_weekly
from app.models import AuditLog
from tests.conftest import seed_id

KARIM, DANA = seed_id("u_karim"), seed_id("u_dana")
APP = "https://computewise.example.edu"
SETTINGS = SimpleNamespace(app_url=APP, job_secret="test-job-secret")


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setattr(unsub_mod, "get_settings", lambda: SETTINGS)
    monkeypatch.setattr(weekly_mod, "get_settings", lambda: SETTINGS)


def params(link):
    q = parse_qs(urlparse(link).query)
    return {k: v[0] for k, v in q.items()}


def click(client, **body):
    return client.post("/email/unsubscribe", json=body)


def test_the_link_points_to_the_app_page():
    link = unsubscribe_link(KARIM, "weekly_professor")
    assert link.startswith(f"{APP}/unsubscribe?")
    assert params(link) == {"u": str(KARIM), "k": "weekly_professor", "s": sign(KARIM, "weekly_professor")}
    assert len(params(link)["s"]) == 32 and "test-job-secret" not in link


@pytest.mark.parametrize("missing", ["app_url", "job_secret"])
def test_no_link_without_the_settings(monkeypatch, missing):
    monkeypatch.setattr(unsub_mod, "get_settings", lambda: SimpleNamespace(**{**vars(SETTINGS), missing: ""}))
    assert unsubscribe_link(KARIM, "weekly_professor") is None


def test_clicking_opts_out_without_a_login(client, session):
    r = click(client, **params(unsubscribe_link(KARIM, "weekly_professor")))
    assert r.status_code == 200 and r.json() == {"kind": "weekly_professor", "name": "Prof. Karim Nassar"}
    assert opted_out(session, KARIM, "weekly_professor")
    (entry,) = session.exec(select(AuditLog).where(AuditLog.action == "email_settings.update")).all()
    assert entry.details == {"changed": {"weekly_professor": False}, "from": "email_link"}

    again = click(client, **params(unsubscribe_link(KARIM, "weekly_professor")))
    assert again.status_code == 200
    assert len(session.exec(select(AuditLog).where(AuditLog.action == "email_settings.update")).all()) == 1


@pytest.mark.parametrize("change", [
    {"u": str(seed_id("u_dana"))},  # someone else's id with Karim's signature
    {"k": "weekly_department"},  # another email with the same signature
    {"s": "0" * 32},  # a made-up signature
    {"k": "password_reset"},  # not a weekly email
])
def test_a_changed_link_is_refused(client, session, change):
    body = {**params(unsubscribe_link(KARIM, "weekly_professor")), **change}
    assert click(client, **body).status_code == 400
    assert not opted_out(session, KARIM, "weekly_professor") and not opted_out(session, DANA, "weekly_department")


def test_every_weekly_email_has_its_readers_own_link(session):
    class LLM:
        def chat(self, messages, tools=None, cache_tag=""):
            return {"content": "Spending went up.", "tool_calls": [], "usage": {"total_tokens": 1}}

    week, now = date(2026, 11, 9), datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
    prof = professor_weekly(session, seed_id("prof_a"), week, llm=LLM(), now=now)
    link = unsubscribe_link(KARIM, "weekly_professor")
    assert f"Unsubscribe: {link}" in prof.text and link.replace("&", "&amp;") in prof.html

    (dept,) = department_weekly(session, seed_id("dept"), week, llm=LLM(), now=now)
    assert unsubscribe_link(DANA, "weekly_department") in dept.text and link not in dept.text
