"""Stored weekly summaries (task 7): asked once, reused, a failure retried after an hour, and
each owner's summary built from his own report only. Seed data, fake model."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlmodel import select

from app.insight.summary_store import RETRY_AFTER, weekly_summary_for
from app.models import WeeklySummary
from tests.conftest import seed_id

DEPT, PROF_A = seed_id("dept"), seed_id("prof_a")
WEEK = date(2026, 11, 9)  # the seed has spend for both professors that week
QUIET = date(2026, 11, 30)  # no spend that week or the week before
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)


class FakeLLM:
    """Answers with a text that has no numbers, so it always passes the number check."""

    def __init__(self, content="Spending went up last week.", error=None):
        self.content, self.error, self.calls = content, error, []

    def chat(self, messages, tools=None, cache_tag=""):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return {"content": self.content, "tool_calls": [], "usage": {"total_tokens": 90}}

    def prompt(self, i=0):
        return self.calls[i][1]["content"]


def rows(session):
    return session.exec(select(WeeklySummary)).all()


def test_asked_once_then_reused(session):
    llm = FakeLLM()
    first = weekly_summary_for(session, WEEK, "department", DEPT, llm=llm, now=NOW)
    assert (first.text, first.why, first.tokens) == ("Spending went up last week.", None, 90)
    again = weekly_summary_for(session, WEEK, "department", DEPT, llm=llm, now=NOW + timedelta(days=3))
    assert again.id == first.id and len(llm.calls) == 1 and len(rows(session)) == 1


def test_a_failure_is_stored_and_retried_after_an_hour(session):
    down = FakeLLM(error=TimeoutError())
    failed = weekly_summary_for(session, WEEK, "department", DEPT, llm=down, now=NOW)
    assert failed.text is None and failed.why == "llm_error: TimeoutError"

    up = FakeLLM()
    soon = weekly_summary_for(session, WEEK, "department", DEPT, llm=up, now=NOW + timedelta(minutes=10))
    assert soon.text is None and up.calls == []  # not asked again yet

    later = weekly_summary_for(session, WEEK, "department", DEPT, llm=up, now=NOW + RETRY_AFTER)
    assert later.id == failed.id and later.text == "Spending went up last week." and later.why is None
    assert len(up.calls) == 1 and len(rows(session)) == 1


def test_a_number_written_by_the_model_is_stored_as_no_summary(session):
    row = weekly_summary_for(session, WEEK, "department", DEPT, llm=FakeLLM("Spending was $123.45."), now=NOW)
    assert row.text is None and row.why == "placeholder_check"


def test_the_department_and_the_professor_get_their_own(session):
    dept_llm, prof_llm = FakeLLM("For the department."), FakeLLM("For Karim.")
    dept = weekly_summary_for(session, WEEK, "department", DEPT, llm=dept_llm, now=NOW)
    prof = weekly_summary_for(session, WEEK, "professor", PROF_A, llm=prof_llm, now=NOW)
    assert dept.id != prof.id and (dept.text, prof.text) == ("For the department.", "For Karim.")
    assert "Rania Khoury" in dept_llm.prompt() and "Karim Nassar" in dept_llm.prompt()
    assert "Rania" not in prof_llm.prompt()  # a professor's summary knows only his own teams
    assert "FYP Team 1" in prof_llm.prompt() and str(PROF_A) not in prof_llm.prompt()


def test_a_week_with_no_spend_asks_nothing(session):
    llm = FakeLLM()
    row = weekly_summary_for(session, QUIET, "department", DEPT, llm=llm, now=NOW)
    assert row.text is None and row.why == "no spend" and llm.calls == []


def test_an_unknown_owner_is_refused(session):
    with pytest.raises(ValueError):
        weekly_summary_for(session, WEEK, "professor", seed_id("dept"), llm=FakeLLM(), now=NOW)
    with pytest.raises(ValueError):
        weekly_summary_for(session, WEEK, "student", DEPT, llm=FakeLLM(), now=NOW)
