"""Fix 3: the sync records each finished run, and the dashboards can tell when it stopped."""

from datetime import timedelta

import pytest
from sqlmodel import select

import app.adapters as adapters
from app.adapters.mock import WORLD
from app.jobs.sync import run_sync
from app.jobs.sync_health import SYNC_RUN_ACTION, SYNC_STALE_AFTER, last_sync_run_at, sync_is_stale
from app.models import AuditLog
from app.models.base import utcnow
from tests.conftest import auth


@pytest.fixture(autouse=True)
def mock_world(monkeypatch):
    monkeypatch.setattr(adapters, "adapter_mode", lambda: "mock")  # never call a real provider
    WORLD.reset()
    yield WORLD
    WORLD.reset()


def runs(session):
    return list(session.exec(select(AuditLog).where(AuditLog.action == SYNC_RUN_ACTION)).all())


def test_no_run_yet_means_stale_and_never(session):
    assert last_sync_run_at(session) is None
    assert sync_is_stale(None) is True


def test_stale_after_fifteen_minutes():
    now = utcnow()
    assert sync_is_stale(now - timedelta(minutes=14), now) is False
    assert sync_is_stale(now - SYNC_STALE_AFTER - timedelta(seconds=1), now) is True


def test_a_finished_sync_records_one_run(session):
    run_sync(session)
    assert len(runs(session)) == 1
    assert last_sync_run_at(session) is not None
    assert sync_is_stale(last_sync_run_at(session)) is False


def test_a_sync_with_nothing_to_poll_still_counts_as_a_run(session):
    # The mock providers are empty: no usage comes back, but the run did finish.
    result = run_sync(session)
    assert result.resources_polled == 0 and result.spend_entries == 0
    assert len(runs(session)) == 1


def test_department_sync_status_shows_a_stale_then_a_fresh_sync(client, session):
    before = client.get("/department/sync", headers=auth("dana")).json()
    assert before["sync_stale"] is True and before["last_sync_run_at"] is None
    run_sync(session)
    after = client.get("/department/sync", headers=auth("dana")).json()
    assert after["sync_stale"] is False and after["last_sync_run_at"] is not None


def test_professor_summary_shows_a_stale_then_a_fresh_sync(client, session):
    before = client.get("/budget/summary", headers=auth("karim")).json()
    assert before["sync_stale"] is True and before["last_sync_run_at"] is None
    run_sync(session)
    after = client.get("/budget/summary", headers=auth("karim")).json()
    assert after["sync_stale"] is False and after["last_sync_run_at"] is not None
