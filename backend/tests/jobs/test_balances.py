"""Fix 5: the hourly account-balance check, on the mock providers.

Seed: the department has two accounts (OpenRouter and RunPod). Professor A and professor B
spend through them, and their teams have a few hundred dollars of budget left this month.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest
from sqlmodel import select

import app.adapters as adapters
from app.adapters.mock import WORLD
from app.insight.wiring import escalation_service
from app.jobs.balances import BALANCE_ACTION, check_account_balances, latest_balances
from app.jobs.sync import run_sync
from app.models import AuditLog, Provider
from tests.conftest import seed_id

DEPT_OR, DEPT_RP = seed_id("cred_dept_or"), seed_id("cred_dept_rp")
T0 = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def mock_world(monkeypatch):
    monkeypatch.setattr(adapters, "adapter_mode", lambda: "mock")  # never call a real provider
    WORLD.reset()
    yield WORLD
    WORLD.reset()


def checks(session):
    return list(session.exec(select(AuditLog).where(AuditLog.action == BALANCE_ACTION)).all())


def warnings(session):
    return [e for e in escalation_service(session).store.escalations()
            if e.kind == "escalate_to_department" and e.target.startswith("account-balance:")]


def test_each_department_account_is_read(session):
    WORLD.balances[Provider.openrouter] = D("4.4402")
    WORLD.balances[Provider.runpod] = D("9.9986")
    result = check_account_balances(session, T0)
    assert result.checked == 2 and result.failed == 0
    got = latest_balances(session, [DEPT_OR, DEPT_RP])
    assert got[DEPT_OR].balance_usd == D("4.4402")
    assert got[DEPT_RP].balance_usd == D("9.9986")
    assert got[DEPT_RP].prepaid is True and got[DEPT_RP].checked_at == T0


def test_a_provider_is_asked_only_once_an_hour(session):
    WORLD.balances[Provider.runpod] = D("50")
    check_account_balances(session, T0)
    WORLD.balances[Provider.runpod] = D("40")

    again = check_account_balances(session, T0 + timedelta(minutes=30))  # too soon
    assert again.checked == 0
    assert latest_balances(session, [DEPT_RP])[DEPT_RP].balance_usd == D("50")
    assert len(checks(session)) == 2

    later = check_account_balances(session, T0 + timedelta(minutes=61))
    assert later.checked == 2
    assert latest_balances(session, [DEPT_RP])[DEPT_RP].balance_usd == D("40")


def test_enough_money_means_no_warning(session):
    check_account_balances(session, T0)  # the mock holds $100,000 per account
    assert warnings(session) == []


def test_budgets_bigger_than_the_money_warn_the_department_once(session):
    WORLD.balances[Provider.openrouter] = D("1")
    WORLD.balances[Provider.runpod] = D("1")
    first = check_account_balances(session, T0)
    assert first.warned == 1
    (warning,) = warnings(session)
    assert "ISSUE:" in warning.reason and "IF IGNORED:" in warning.reason
    assert "$2.00" in warning.reason  # the money on both accounts

    again = check_account_balances(session, T0 + timedelta(minutes=61))  # same problem, within 24 h
    assert again.warned == 0
    assert len(warnings(session)) == 1


def test_the_warning_names_the_teams_behind_the_total(session):
    WORLD.balances[Provider.openrouter] = D("1")
    WORLD.balances[Provider.runpod] = D("1")
    check_account_balances(session, T0)
    (warning,) = warnings(session)
    # Seed: Research Lab $114.80 left (Prof. B), FYP Team 1 $79.20, FYP Team 2 $9 (Prof. A).
    assert "Research Lab (Prof. Rania Khoury) $114.80" in warning.reason
    assert "FYP Team 1 (Prof. Karim Nassar) $79.20" in warning.reason
    assert "Balances read Nov 20, 12:00 UTC" in warning.reason


def test_a_waiting_warning_shows_the_latest_balances(session):
    WORLD.balances[Provider.openrouter] = D("1")
    WORLD.balances[Provider.runpod] = D("1")
    check_account_balances(session, T0)
    WORLD.balances[Provider.runpod] = D("3")
    check_account_balances(session, T0 + timedelta(minutes=61))
    (warning,) = warnings(session)
    assert warning.status == "pending"
    assert "($4.00)" in warning.reason and "13:01 UTC" in warning.reason  # not the $2.00 it was raised with


def test_a_waiting_warning_closes_itself_once_the_money_covers_the_budgets(session):
    WORLD.balances[Provider.openrouter] = D("1")
    WORLD.balances[Provider.runpod] = D("1")
    check_account_balances(session, T0)
    WORLD.balances[Provider.runpod] = D("1000")
    check_account_balances(session, T0 + timedelta(minutes=61))
    (warning,) = warnings(session)
    assert warning.status == "approved" and warning.result["resolved"] is True
    assert warning.decided_by is None  # nobody decided: the problem went away


def test_an_invoiced_account_never_runs_dry_so_nobody_is_warned(session):
    WORLD.balances[Provider.openrouter] = D("1")
    WORLD.balances[Provider.runpod] = D("1")
    WORLD.postpaid.add(Provider.runpod)
    assert check_account_balances(session, T0).warned == 0
    assert warnings(session) == []


def test_a_provider_that_is_down_is_skipped_and_retried_in_an_hour(session):
    WORLD.outage = True
    result = check_account_balances(session, T0)
    assert result.checked == 0 and result.failed == 2
    assert latest_balances(session, [DEPT_OR, DEPT_RP]) == {}
    assert warnings(session) == []  # nothing to compare

    WORLD.outage = False
    assert check_account_balances(session, T0 + timedelta(minutes=5)).failed == 0  # not asked again yet
    assert check_account_balances(session, T0 + timedelta(minutes=61)).checked == 2


def test_the_sync_job_runs_the_check(session):
    run_sync(session, now=T0)
    assert set(latest_balances(session, [DEPT_OR, DEPT_RP])) == {DEPT_OR, DEPT_RP}
