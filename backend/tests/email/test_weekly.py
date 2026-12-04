"""The professor's weekly email (task 8): what it holds, what it leaves out, and no email for an
empty week. Seed data, a fake model for the summary, nothing is sent here."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from app.email import weekly as weekly_mod
from app.email.weekly import professor_weekly, week_label
from app.insight.wiring import escalation_service
from app.models import Notification
from tests.conftest import seed_id

PROF_A, PROF_B = seed_id("prof_a"), seed_id("prof_b")
FYP1, FYP2, LAB = seed_id("fyp1"), seed_id("fyp2"), seed_id("research_lab")
WEEK = date(2026, 11, 9)  # the seed has spend for both professors that week
QUIET = date(2026, 11, 30)  # no spend that week or the week before
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
IN_WEEK = datetime(2026, 11, 11, 9, 0, tzinfo=timezone.utc)


class FakeLLM:
    def __init__(self, content="Your teams spent more than the week before.", error=None):
        self.content, self.error, self.calls = content, error, []

    def chat(self, messages, tools=None, cache_tag=""):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return {"content": self.content, "tool_calls": [], "usage": {"total_tokens": 70}}


@pytest.fixture(autouse=True)
def app_url(monkeypatch):
    monkeypatch.setattr(weekly_mod, "get_settings", lambda: SimpleNamespace(app_url="https://computewise.example.edu"))


def warn(session, team, message, at=IN_WEEK):
    session.add(Notification(group_id=team, message=message, created_at=at))
    session.flush()


def propose(session, team=FYP1, professor=PROF_A, issue="Omar's pod has been idle for 30 hours."):
    escalation_service(session).create(
        "propose_pod_stop", "pod-1", f"ISSUE: {issue}\nEVIDENCE: y\nPROPOSED ACTION: Stop it\nIF IGNORED: w",
        str(professor), team_id=str(team))


def test_the_full_email(session):
    warn(session, FYP2, "FYP Team 2 is projected to run out of budget in 4 days.")
    propose(session)
    email = professor_weekly(session, PROF_A, WEEK, llm=FakeLLM(), now=NOW)

    assert email.to == "karim.nassar@cs.example.edu" and email.user_id == seed_id("u_karim")
    assert email.subject == "ComputeWise: your teams' week, Nov 9 to Nov 15"
    text = email.text
    assert text.startswith("Hello Prof. Karim Nassar,")
    assert "Your teams spent more than the week before." in text
    assert "Spend last week (Nov 9 to Nov 15): $61.80" in text  # the same number as the weekly report
    assert "Warnings sent to your teams (1):\n  - Nov 11, FYP Team 2: FYP Team 2 is projected to run out" in text
    assert "Waiting for your decision (1):\n  - Stop a pod, FYP Team 1: Omar's pod has been idle for 30 hours." in text
    assert "Open your dashboard: https://computewise.example.edu" in text
    assert "Written by AI" in email.html and 'href="https://computewise.example.edu"' in email.html


def test_only_his_own_teams(session):
    warn(session, LAB, "Research Lab is past 80% of its budget.")  # Rania's team
    propose(session, team=LAB, professor=PROF_B, issue="Rania's pod is idle.")
    email = professor_weekly(session, PROF_A, WEEK, llm=FakeLLM(), now=NOW)
    assert "Research Lab" not in email.text and "Rania" not in email.text
    assert "No warnings were sent to your teams." in email.text
    assert "Nothing is waiting for your decision." in email.text


def test_a_warning_from_another_week_is_left_out(session):
    warn(session, FYP1, "An old warning.", at=datetime(2026, 11, 3, tzinfo=timezone.utc))
    assert "An old warning." not in professor_weekly(session, PROF_A, WEEK, llm=FakeLLM(), now=NOW).text


def test_no_summary_when_the_model_fails_and_the_rest_is_there(session):
    email = professor_weekly(session, PROF_A, WEEK, llm=FakeLLM(error=TimeoutError()), now=NOW)
    assert "Written by AI" not in email.html and "Spend last week" in email.text


def test_text_from_the_database_is_escaped_in_html(session):
    warn(session, FYP1, "<script>alert(1)</script> & more")
    email = professor_weekly(session, PROF_A, WEEK, llm=FakeLLM(), now=NOW)
    assert "<script>" not in email.html and "&lt;script&gt;alert(1)&lt;/script&gt; &amp; more" in email.html


def test_an_empty_week_gives_no_email_and_asks_no_model(session):
    llm = FakeLLM()
    assert professor_weekly(session, PROF_A, QUIET, llm=llm, now=NOW) is None
    assert llm.calls == []


def test_something_waiting_is_enough_for_an_email(session):
    propose(session)
    email = professor_weekly(session, PROF_A, QUIET, llm=FakeLLM(), now=NOW)
    assert email is not None and "Waiting for your decision (1)" in email.text
    assert "Spend last week (Nov 30 to Dec 6): $0.00, no spend the week before." in email.text


def test_an_unknown_professor_is_refused(session):
    with pytest.raises(ValueError):
        professor_weekly(session, seed_id("dept"), WEEK, llm=FakeLLM(), now=NOW)


def test_week_label():
    assert week_label(date(2026, 11, 30)) == "Nov 30 to Dec 6"


def test_questions_for_the_analyst_are_links_that_ask_them(session):
    from urllib.parse import parse_qs, urlparse

    email = professor_weekly(session, PROF_A, WEEK, llm=FakeLLM(), now=NOW)
    text = email.text
    assert "Ask the analyst why:" in text
    # The seed's week: FYP Team 2 rose most and spent most, so it is asked about once, then the general one
    assert "  - Why did FYP Team 2 spend more last week than the week before?" in text
    link = next(line.strip() for line in text.splitlines() if line.strip().startswith("https://computewise.example.edu/?ask="))
    assert parse_qs(urlparse(link).query)["ask"] == ["Why did FYP Team 2 spend more last week than the week before?"]
    assert "Ask the analyst why</h3>" in email.html and "?ask=Why%20did%20FYP%20Team%202" in email.html
    assert "Research Lab" not in text  # only his own teams


def test_no_question_links_without_app_url(session, monkeypatch):
    monkeypatch.setattr(weekly_mod, "get_settings", lambda: SimpleNamespace(app_url=""))
    email = professor_weekly(session, PROF_A, WEEK, llm=FakeLLM(), now=NOW)
    assert "Ask the analyst" not in email.text and "?ask=" not in email.html

