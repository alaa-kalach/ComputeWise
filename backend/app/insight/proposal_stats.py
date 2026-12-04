"""How the review's proposals were received (task 12): a live quality signal.

Every proposal the review makes (stop a pod, disable a key, move budget, raise to the
department, delete a long-stopped pod) is approved or rejected by a person. How often people
say yes, per kind, shows whether the proposals are worth making, from real use rather than
test scenarios: a kind that is mostly rejected is noise to its readers.

    summarize(rows, now)          plain function over escalation rows (tested without a database)
    proposal_stats(session, ...)  the rows a department admin or a professor may see, summarized

Counts per kind: approved, rejected, failed (approved, but carrying it out failed), waiting.
approval_rate = (approved + failed) / everything decided: "failed" was still a yes.
median_hours_to_decide: from the proposal to the decision, over the decided ones.
recent_rejections: the latest notes people gave when saying no, the most useful feedback.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Optional

from sqlmodel import Session, or_, select

from app.models import Escalation, Professor

KIND_TEXT = {
    "propose_pod_stop": "Stop a pod",
    "propose_key_disable": "Disable a key",
    "propose_budget_change": "Move budget between teams",
    "propose_pod_terminate": "Delete a long-stopped pod",
    "escalate_to_department": "Raised to the department",
}
RECENT_REJECTIONS = 5


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def summarize(rows: Iterable[Escalation]) -> dict:
    rows = list(rows)
    kinds: dict[str, dict] = {}
    for kind in [k for k in KIND_TEXT if any(r.kind == k for r in rows)] + sorted(
            {r.kind for r in rows} - set(KIND_TEXT)):
        mine = [r for r in rows if r.kind == kind]
        counts = {s: sum(1 for r in mine if r.status == s) for s in ("approved", "rejected", "failed", "pending")}
        decided = counts["approved"] + counts["rejected"] + counts["failed"]
        hours = [(_utc(r.decided_at) - _utc(r.created_at)).total_seconds() / 3600
                 for r in mine if r.decided_at is not None]
        kinds[kind] = {
            "label": KIND_TEXT.get(kind, kind),
            "total": len(mine),
            **counts,
            "decided": decided,
            "approval_rate": round((counts["approved"] + counts["failed"]) / decided, 3) if decided else None,
            "median_hours_to_decide": round(median(hours), 1) if hours else None,
        }
    decided_all = sum(k["decided"] for k in kinds.values())
    yes_all = sum(k["approved"] + k["failed"] for k in kinds.values())
    rejections = sorted((r for r in rows if r.status == "rejected" and r.decided_at is not None),
                        key=lambda r: _utc(r.decided_at), reverse=True)[:RECENT_REJECTIONS]
    return {
        "total": len(rows),
        "decided": decided_all,
        "waiting": sum(k["pending"] for k in kinds.values()),
        "approval_rate": round(yes_all / decided_all, 3) if decided_all else None,
        "kinds": [{"kind": k, **v} for k, v in kinds.items()],
        "recent_rejections": [
            {"kind": r.kind, "label": KIND_TEXT.get(r.kind, r.kind), "decided_at": _utc(r.decided_at).isoformat(),
             "note": r.note or ""}
            for r in rejections
        ],
    }


def proposal_stats(session: Session, *, department_ids: Optional[Iterable[uuid.UUID]] = None,
                   professor_id: Optional[uuid.UUID] = None, days: Optional[int] = None,
                   now: Optional[datetime] = None) -> dict:
    """The proposals a department admin (his departments: to their professors and to the
    department itself) or a professor (to him) may see, summarized. days limits it to the
    proposals made in the last `days` days; None = all of them."""
    query = select(Escalation)
    if professor_id is not None:
        query = query.where(Escalation.recipient_type == "professor", Escalation.recipient_id == professor_id)
    elif department_ids is not None:
        depts = list(department_ids)
        profs = select(Professor.id).where(Professor.department_id.in_(depts))  # type: ignore[attr-defined]
        query = query.where(or_(
            (Escalation.recipient_type == "professor") & (Escalation.recipient_id.in_(profs)),  # type: ignore[attr-defined]
            (Escalation.recipient_type == "department") & (Escalation.recipient_id.in_(depts)),  # type: ignore[attr-defined]
        ))
    if days is not None:
        since = (now or datetime.now(timezone.utc)) - timedelta(days=days)
        query = query.where(Escalation.created_at >= since)
    out = summarize(session.exec(query).all())
    out["days"] = days
    return out
