"""D15: when a terminated pod's RunPod bill is final, the ledger is made to match it, once.

Seed: Omar's pod in FYP Team 1, last recorded total $12.30 (the sync's estimate).
"""

from datetime import timedelta
from decimal import Decimal as D

import pytest
from sqlmodel import select

import app.adapters as adapters
from app.adapters import ResourceState
from app.adapters.mock import WORLD, MockResource
from app.budget.api import current_period
from app.jobs.sync import run_sync
from app.models import IssuedResource, LedgerEntry, LedgerType, ResourceStatus
from app.models.base import utcnow
from tests.conftest import seed_id

OMAR_POD = seed_id("res_omar_pod")


@pytest.fixture(autouse=True)
def mock_world(monkeypatch):
    monkeypatch.setattr(adapters, "adapter_mode", lambda: "mock")  # never call a real provider
    WORLD.reset()
    yield WORLD
    WORLD.reset()


def terminated(session, hours_ago, bill):
    """Omar's pod ended `hours_ago`; RunPod's bill for it is now `bill`."""
    r = session.get(IssuedResource, OMAR_POD)
    r.status = ResourceStatus.terminated
    r.updated_at = utcnow() - timedelta(hours=hours_ago)
    session.add(r)
    session.flush()
    WORLD.resources[r.external_ref] = MockResource(
        provider=r.provider, name="seed", user_id=str(r.user_id), group_id=str(r.group_id),
        state=ResourceState.gone, total_usd=D(bill),
    )


def corrections(session):
    return list(session.exec(select(LedgerEntry).where(
        LedgerEntry.resource_id == OMAR_POD, LedgerEntry.type == LedgerType.spend,
        LedgerEntry.period == current_period(), LedgerEntry.note.is_not(None),  # type: ignore[union-attr]
    )).all())


def test_a_lower_bill_gives_the_money_back(session):
    terminated(session, hours_ago=13, bill="11.8")  # we recorded 12.30
    assert run_sync(session).pods_reconciled == 1
    [line] = corrections(session)
    assert line.amount == D("0.5")  # a spend line with the opposite sign: money back
    assert line.credential_id is not None and "D15" in line.note


def test_a_higher_bill_adds_the_missing_spend(session):
    terminated(session, hours_ago=13, bill="12.7")
    run_sync(session)
    [line] = corrections(session)
    assert line.amount == D("-0.4")


def test_it_happens_only_once(session):
    terminated(session, hours_ago=13, bill="11.8")
    run_sync(session)
    run_sync(session)
    assert len(corrections(session)) == 1


def test_it_waits_while_the_bill_may_still_be_arriving(session):
    terminated(session, hours_ago=2, bill="11.8")
    assert run_sync(session).pods_reconciled == 0
    assert corrections(session) == []


def test_no_bill_yet_means_try_again_later(session):
    terminated(session, hours_ago=13, bill="0")
    run_sync(session)
    assert corrections(session) == []
    assert "billing_reconciled_at" not in (session.get(IssuedResource, OMAR_POD).details or {})


def test_a_matching_bill_writes_nothing_but_is_marked_done(session):
    terminated(session, hours_ago=13, bill="12.3")
    assert run_sync(session).pods_reconciled == 1
    assert corrections(session) == []
