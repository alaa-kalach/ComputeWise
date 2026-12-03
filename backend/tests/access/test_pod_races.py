"""Two pod requests for the same team at the same moment (the group lock in app/access/pods.py).

The other pod tests share one connection and one rolled-back transaction, so they can't race.
Here every request runs on its own connection, as in production, and commits for real, so this
module does NOT use the shared `session`/`fresh_sync` fixtures (an uncommitted row there is
invisible to these connections, and would block the cleanup). The `real_db` fixture commits
what it needs and deletes everything the test wrote afterwards.
"""

import threading
import time
from decimal import Decimal

import pytest
from sqlmodel import select

import app.adapters as adapters_pkg
from app.access import pods as pods_mod
from app.access.pods import available_budget
from app.adapters.mock import WORLD
from app.budget.ledger import period_of
from app.core.audit import write_audit
from app.jobs.sync_health import SYNC_RUN_ACTION
from app.models import AuditLog, IssuedResource, LedgerEntry, LedgerType, Provider, ScopeType
from app.models.base import utcnow
from tests.access.test_pods import A4000, DEPT_RP, FYP1, OMAR, ONE_A4000_HOUR, SEED_POD_HOUR
from tests.conftest import auth


@pytest.fixture(autouse=True)
def mock_runpod(monkeypatch):
    monkeypatch.setattr(adapters_pkg, "adapter_mode", lambda: "mock")
    WORLD.reset()
    pods_mod._gpu_cache.clear()
    yield
    WORLD.reset()


@pytest.fixture
def real_db(engine, monkeypatch):
    """A client whose requests each get their own session, a helper that commits a budget,
    and RunPod calls that take half a second, so two requests overlap."""
    from fastapi.testclient import TestClient
    from sqlalchemy import text
    from sqlmodel import Session

    from app.adapters.mock import MockRunPodAdapter
    from app.core.db import get_session
    from app.main import app

    def own_session():
        with Session(engine) as s:
            yield s

    for name in ("issue", "resume"):
        original = getattr(MockRunPodAdapter, name)

        def slow(self, *args, _original=original):
            time.sleep(0.5)  # long enough for the other request to reach the lock
            return _original(self, *args)

        monkeypatch.setattr(MockRunPodAdapter, name, slow)

    ledger_ids: list = []
    with Session(engine) as s:  # a sync that just finished, committed (see the module docstring)
        write_audit(s, None, SYNC_RUN_ACTION, "job", "sync", {"test": True})
        s.commit()

    def leave(left: str) -> None:
        with Session(engine) as s:
            gap = available_budget(s, FYP1, OMAR) - Decimal(left)
            entry = LedgerEntry(
                scope_type=ScopeType.user, scope_id=OMAR, group_id=FYP1, period=period_of(utcnow()),
                type=LedgerType.spend, amount=-gap, provider=Provider.runpod, credential_id=DEPT_RP,
            )
            s.add(entry)
            s.commit()
            ledger_ids.append(entry.id)

    app.dependency_overrides[get_session] = own_session
    try:
        yield TestClient(app), leave, engine
    finally:
        app.dependency_overrides.clear()
        # ledger_entries and audit_log are append-only (a trigger refuses DELETE). In ONE
        # transaction: triggers off, delete only what this test wrote, triggers back on. The
        # ALTERs lock both tables until the commit, so no one else ever sees them off.
        with Session(engine) as s:
            pods = [str(i) for i in s.exec(select(IssuedResource.id).where(
                IssuedResource.external_ref.startswith("mockpod-"))).all()]  # type: ignore[attr-defined]
            s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_append_only"))
            s.execute(text("ALTER TABLE ledger_entries DISABLE TRIGGER ledger_entries_append_only"))
            if pods:
                s.execute(text("DELETE FROM audit_log WHERE target_id = ANY(:ids)"), {"ids": pods})
            s.execute(text("DELETE FROM audit_log WHERE action = :a AND details->>'test' = 'true'"),
                      {"a": SYNC_RUN_ACTION})
            s.execute(text("DELETE FROM issued_resources WHERE external_ref LIKE 'mockpod-%'"))
            if ledger_ids:
                s.execute(text("DELETE FROM ledger_entries WHERE id = ANY(:ids)"), {"ids": ledger_ids})
            s.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_append_only"))
            s.execute(text("ALTER TABLE ledger_entries ENABLE TRIGGER ledger_entries_append_only"))
            s.commit()


def at_the_same_time(*calls):
    """Run the calls in parallel threads, released together; return their responses in order."""
    start = threading.Barrier(len(calls))
    out: list = [None] * len(calls)

    def run(i, call):
        start.wait()
        out[i] = call()

    threads = [threading.Thread(target=run, args=(i, c)) for i, c in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return out


ROOM_FOR_ONE = str(SEED_POD_HOUR + ONE_A4000_HOUR + Decimal("0.10"))  # beside the seed pod: one new pod, not two


def test_two_launches_at_the_same_time(real_db):
    client, leave, _ = real_db
    leave(ROOM_FOR_ONE)
    post = lambda: client.post("/pods", headers=auth("omar"), json=A4000)  # noqa: E731
    a, b = at_the_same_time(post, post)
    assert sorted([a.status_code, b.status_code]) == [201, 409]
    refused = a if a.status_code == 409 else b
    assert refused.json()["reason"] == "budget" and "2 running pods" in refused.json()["detail"]
    assert len(WORLD.resources) == 1  # only one pod ever reached RunPod


def test_two_starts_at_the_same_time(real_db):
    client, leave, _ = real_db
    ids = []
    for _ in range(2):
        r = client.post("/pods", headers=auth("omar"), json=A4000)
        assert r.status_code == 201, r.text
        assert client.post(f"/pods/{r.json()['id']}/stop", headers=auth("omar")).status_code == 200
        ids.append(r.json()["id"])
    leave(ROOM_FOR_ONE)  # room to restart one of the two
    a, b = at_the_same_time(*[lambda i=i: client.post(f"/pods/{i}/start", headers=auth("omar")) for i in ids])
    assert sorted([a.status_code, b.status_code]) == [200, 409]
    assert (a if a.status_code == 409 else b).json()["reason"] == "budget"
    assert sum(r.state.value == "active" for r in WORLD.resources.values()) == 1


def test_the_same_pod_started_twice_at_once(real_db):
    from sqlmodel import Session

    client, _, engine = real_db
    r = client.post("/pods", headers=auth("omar"), json=A4000)
    assert r.status_code == 201, r.text
    pod_id = r.json()["id"]
    client.post(f"/pods/{pod_id}/stop", headers=auth("omar"))
    start = lambda: client.post(f"/pods/{pod_id}/start", headers=auth("omar"))  # noqa: E731
    a, b = at_the_same_time(start, start)
    assert sorted([a.status_code, b.status_code]) == [200, 409]
    assert (a if a.status_code == 409 else b).json()["reason"] == "not_stopped"
    with Session(engine) as s:
        starts = s.exec(select(AuditLog).where(AuditLog.action == "pod.start", AuditLog.target_id == pod_id)).all()
    assert len(starts) == 1  # RunPod was asked to resume it once
