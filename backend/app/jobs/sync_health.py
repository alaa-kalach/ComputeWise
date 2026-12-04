"""Is the sync alive? (Fix 3)

Every finished sync run writes one audit entry, `sync.run`. "Last sync" is the newest of
those, NOT the newest usage reading: a run with no live keys, or with every provider down,
still counts as a run, and a team with no usage must not look like a dead sync.

The sync cannot report its own death, so nothing is stored when it stops. Whoever shows the
page asks "when did the last run finish?" and compares it with the clock.

Used by: the sync job (writes), the department sync status and the professor summary
(banner), and the pre-launch check (refuses launches while the sync is stale).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func
from sqlmodel import Session, select

from app.models import AuditLog
from app.models.base import utcnow

SYNC_RUN_ACTION = "sync.run"
SYNC_STALE_AFTER = timedelta(minutes=15)  # the sync runs every 5 minutes (D4): three missed runs


def last_sync_run_at(session: Session) -> datetime | None:
    """When the newest finished sync run was recorded; None = no run has ever finished."""
    return session.exec(select(func.max(AuditLog.at)).where(AuditLog.action == SYNC_RUN_ACTION)).one()


def sync_is_stale(last_run: datetime | None, now: datetime | None = None) -> bool:
    """True when no run finished in the last 15 minutes (or none ever did)."""
    return last_run is None or (now or utcnow()) - last_run > SYNC_STALE_AFTER


def stale_sync_problem(session: Session, now: datetime | None = None) -> str | None:
    """None when the data is fresh; otherwise one sentence saying why the workflow must decide nothing.

    The workflow reads spend that the sync writes. If the sync has not finished a run in 15 minutes
    (or never has), the numbers may be old, so no warning or proposal is made from them."""
    last = last_sync_run_at(session)
    if not sync_is_stale(last, now):
        return None
    if last is None:
        return "stale data: no sync run has ever finished"
    return "stale data: the last sync run finished more than 15 minutes ago"
