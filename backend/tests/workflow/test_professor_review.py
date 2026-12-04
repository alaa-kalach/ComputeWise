"""The professor review workflow. The rules and the text need no database; the last tests read the seed."""
import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import select

import app.adapters as adapters_pkg
from app.adapters.mock import WORLD
from app.agent.gates import reason_missing
from app.models import Escalation
from app.workflow import templates
from app.workflow.professor_review import ProfessorFacts, decide_professor, review_professor
from tests.conftest import seed_id


def budget(credential="department", ceiling=400.0, spent=100.0, demand=300.0):
    return {"status": "ok", "name": "Prof. Karim Nassar", "credential": credential, "grant_ceiling_usd": ceiling,
            "spent_usd": spent, "projected_demand_usd": demand, "will_exceed_ceiling": ceiling is not None and demand > ceiling,
            "tracking_only": False, "team_ids": []}


JUMP = {"resource_id": "key-1", "latest_usd": 9.0, "baseline_usd": 1.0, "ratio": 9.0,
        "team_name": "FYP Team 2", "label": "Jad's key demo"}


def facts(b=None, jumps=(), problems=()):
    return ProfessorFacts("prof-1", "Prof. Karim Nassar", b if b is not None else budget(), list(jumps), list(problems))


# ---------------------------------------------------------------- the rules
def test_a_professor_under_his_ceiling_with_no_jump_gets_nothing():
    assert decide_professor(facts()) == []


def test_a_professor_who_pays_himself_is_only_observed():
    assert decide_professor(facts(budget("own", demand=900.0), jumps=[JUMP])) == []


def test_demand_over_the_ceiling_escalates_once():
    out = decide_professor(facts(budget(demand=450.0)))
    assert [a.kind for a in out] == ["escalate_to_department"] and out[0].target == "prof-1"


def test_a_spend_jump_escalates_even_far_below_the_ceiling():
    out = decide_professor(facts(budget(demand=50.0), jumps=[JUMP]))
    assert [a.kind for a in out] == ["escalate_to_department"]


def test_both_issues_are_one_escalation_not_two():
    assert len(decide_professor(facts(budget(demand=450.0), jumps=[JUMP]))) == 1


def test_a_tracking_only_professor_has_no_ceiling_to_exceed():
    assert decide_professor(facts(budget(ceiling=None, demand=900.0))) == []


def test_a_failed_read_means_nothing_is_decided():
    assert decide_professor(facts(budget(demand=450.0), jumps=[JUMP], problems=["FYP Team 2 usage: failed"])) == []


# ---------------------------------------------------------------- the text
def text_for(f):
    (a,) = decide_professor(f)
    return templates.write(a.kind, a.facts)


def test_the_reason_has_the_four_lines_and_the_evidence():
    t = text_for(facts(budget(demand=450.0, spent=120.0), jumps=[JUMP]))
    assert not reason_missing(t)
    assert "$400.00" in t and "$450.00" in t and "$120.00" in t  # ceiling, demand, spent
    assert "Jad's key demo" in t and "$9.00" in t and "$1.00" in t  # the jump


def test_a_ceiling_only_reason_does_not_mention_a_jump():
    t = text_for(facts(budget(demand=450.0)))
    assert "jumped" not in t and "raise his ceiling" in t


# ---------------------------------------------------------------- on the seeded database
NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def mock_providers(monkeypatch):
    monkeypatch.setattr(adapters_pkg, "adapter_mode", lambda: "mock")
    WORLD.reset()
    yield
    WORLD.reset()


def test_a_dry_run_on_the_seed_reads_everything_and_changes_nothing(session, mock_providers, fresh_sync):
    before = len(session.exec(select(Escalation)).all())
    out = review_professor(session, seed_id("prof_a"), NOW, act=False)
    assert out.problems == [] and out.results == []
    assert len(session.exec(select(Escalation)).all()) == before


def test_a_second_review_is_stopped_by_the_cooldown(session, mock_providers, fresh_sync):
    first = review_professor(session, seed_id("prof_a"), NOW)
    assert all(r["status"] == "ok" for r in first.results)
    second = review_professor(session, seed_id("prof_a"), NOW)
    assert not any(r.get("created") for r in second.results)


def test_an_unknown_professor_is_a_problem_not_a_crash(session, mock_providers, fresh_sync):
    out = review_professor(session, uuid.uuid4(), NOW)
    assert out.actions == [] and out.problems


def test_the_department_template_passes_the_number_check():
    from app.workflow.writer import check_text

    (a,) = decide_professor(facts(budget(demand=450.0, spent=120.0), jumps=[JUMP]))
    assert check_text(a.kind, a.facts, templates.write(a.kind, a.facts)) == []


def test_stale_sync_means_no_escalation(session, mock_providers):
    before = len(session.exec(select(Escalation)).all())
    out = review_professor(session, seed_id("prof_a"), NOW)
    assert out.actions == [] and out.results == []
    assert any("stale" in p for p in out.problems)
    assert len(session.exec(select(Escalation)).all()) == before
