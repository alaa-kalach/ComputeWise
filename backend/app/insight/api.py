"""A6 + A7 endpoints (Person 3): escalations, notifications and reports.

Thin layer over the tested services: EscalationService (A6) and ReportService (A7) do the
work and the role rules; this file turns the web request into an Actor, calls them and
shapes the answer like docs/contract/openapi.yaml (UUID ids, money as 4-decimal strings).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel
from sqlalchemy import or_
from sqlmodel import select

from app.core.money import money_str
from app.core.scoping import Scope, ScopeDep
from app.insight import models as m
from app.insight import reports as rep
from app.insight.escalations import InvalidState, PermissionDenied
from app.insight.wiring import escalation_service, report_service
from app.models import AuditLog, Group, IssuedResource, User
from app.models import Notification as NotificationRow

router = APIRouter(tags=["insight"])


# ====================================================================== who is asking
def _actor(me) -> m.Actor:
    role = m.ROLE_DEPARTMENT_ADMIN if me.is_admin else m.ROLE_PROFESSOR if me.professor_id else m.ROLE_USER
    dept = sorted(map(str, me.admin_department_ids))
    return m.Actor(
        user_id=str(me.id), role=role,
        professor_id=str(me.professor_id) if me.professor_id else None,
        department_id=dept[0] if dept else None,
    )


def _can_act(me):
    """The recipient decides. A person can be a professor and a department admin at once
    (D21), so we check the professor id AND every department he administers."""
    admin_depts = {str(d) for d in me.admin_department_ids}
    prof = str(me.professor_id) if me.professor_id else None

    def can_act(actor: m.Actor, e: m.Escalation) -> bool:
        if e.recipient_type == m.PROFESSOR:
            return prof is not None and prof == str(e.recipient_id)
        return str(e.recipient_id) in admin_depts

    return can_act


def _service(scope: Scope):
    # Real approval actions (stop pod, disable key, change budget) plug in as `executors`.
    from app.insight.executors import build_executors

    return escalation_service(scope.session, build_executors(scope.session, scope.me), can_act=_can_act(scope.me))


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


# ====================================================================== escalations
class EscalationOut(BaseModel):
    id: uuid.UUID
    kind: str
    target: str
    reason: str
    recipient_type: str
    group_id: Optional[uuid.UUID] = None
    status: str
    created_at: datetime
    decided_at: Optional[datetime] = None
    note: Optional[str] = None
    result: Optional[dict[str, Any]] = None


class RejectIn(BaseModel):
    note: str = ""


def _escalation_out(e: m.Escalation) -> EscalationOut:
    return EscalationOut(
        id=e.id, kind=e.kind, target=e.target, reason=e.reason, recipient_type=e.recipient_type,
        group_id=e.team_id, status=e.status, created_at=_utc(e.created_at),
        decided_at=_utc(e.decided_at), note=e.note or None, result=e.result,
    )


@router.get("/escalations", response_model=list[EscalationOut])
def list_escalations(scope: ScopeDep, status_filter: Optional[str] = Query(None, alias="status")) -> list[EscalationOut]:
    if status_filter is not None and status_filter not in (m.PENDING, m.APPROVED, m.REJECTED, m.FAILED):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "status must be pending, approved, rejected or failed")
    svc = _service(scope)
    return [_escalation_out(e) for e in svc.list_for(_actor(scope.me), status_filter)]


def _in_scope(scope: Scope, team_id: str) -> bool:
    visible = {str(g) for g in scope.session.exec(scope.group_ids()).all()}
    return str(team_id) in visible


def _decide(scope: Scope, escalation_id: uuid.UUID, action: str, note: str = "") -> EscalationOut:
    svc = _service(scope)
    found = svc.store.get_escalation(str(escalation_id))
    # An escalation of a team outside the caller's scope answers 404, the same as an unknown id,
    # so the status code does not reveal that it exists. Inside the scope, a caller who may not
    # decide it (the department admin on a professor's decision) still gets 403.
    if found is None or (found.team_id is not None and not _in_scope(scope, found.team_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Escalation not found")
    actor = _actor(scope.me)
    try:
        e = svc.approve(str(escalation_id), actor) if action == "approve" else svc.reject(str(escalation_id), actor, note)
    except PermissionDenied as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from None
    except InvalidState as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    scope.session.commit()  # the decision was saved by the store; this saves its audit entry
    return _escalation_out(e)


@router.post("/escalations/{escalation_id}/approve", response_model=EscalationOut)
def approve_escalation(escalation_id: uuid.UUID, scope: ScopeDep) -> EscalationOut:
    return _decide(scope, escalation_id, "approve")


@router.post("/escalations/{escalation_id}/reject", response_model=EscalationOut)
def reject_escalation(escalation_id: uuid.UUID, scope: ScopeDep, body: Optional[RejectIn] = None) -> EscalationOut:
    return _decide(scope, escalation_id, "reject", (body.note if body else ""))


# ====================================================================== notifications
class NotificationOut(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    message: str
    level: str
    read: bool
    created_at: datetime


@router.get("/notifications", response_model=list[NotificationOut])
def list_notifications(scope: ScopeDep, unread_only: bool = False) -> list[NotificationOut]:
    q = select(NotificationRow).where(NotificationRow.group_id.in_(scope.group_ids()))  # type: ignore[attr-defined]
    if unread_only:
        q = q.where(NotificationRow.read == False)  # noqa: E712
    q = q.order_by(NotificationRow.created_at.desc())  # type: ignore[attr-defined]
    return [NotificationOut.model_validate(r, from_attributes=True) for r in scope.session.exec(q).all()]


@router.post("/notifications/{notification_id}/read", response_model=NotificationOut)
def mark_notification_read(notification_id: uuid.UUID, scope: ScopeDep) -> NotificationOut:
    row = scope.session.exec(
        select(NotificationRow).where(
            NotificationRow.id == notification_id,
            NotificationRow.group_id.in_(scope.group_ids()),  # type: ignore[attr-defined]
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    row.read = True
    scope.session.add(row)
    scope.session.commit()
    scope.session.refresh(row)
    return NotificationOut.model_validate(row, from_attributes=True)


# ====================================================================== reports
def _m(value: Any) -> str:
    return money_str(Decimal(str(value)))


def _forbidden(exc: PermissionDenied) -> HTTPException:
    return HTTPException(status.HTTP_403_FORBIDDEN, str(exc))


def _reports(scope):
    """The report service limited to the caller's departments. A department admin sees only his
    own departments; a professor's report is cut to his own row by ReportService anyway."""
    depts = scope.me.admin_department_ids if scope.me.is_admin else None
    return report_service(scope.session, depts)


def _billing_row(r: dict) -> dict:
    out = {"professor_id": str(r["professor_id"]), "professor_name": r.get("professor_name", "")}
    for k in ("billable", "observed", "unassigned", "total", "openrouter", "runpod"):
        out[k] = _m(r[k])
    return out


def _last_full_week() -> date:
    """The Monday of the last full week."""
    today = datetime.now(timezone.utc).date()
    return today - timedelta(days=today.weekday() + 7)


@router.get("/reports/weekly")
def weekly(scope: ScopeDep, week_start: Optional[date] = None) -> dict:
    if week_start is None:
        week_start = _last_full_week()
    actor = _actor(scope.me)
    try:
        mine = _service(scope).list_for(actor)
        r = _reports(scope).weekly_report(actor, week_start, escalations=mine)
    except PermissionDenied as exc:
        raise _forbidden(exc) from None
    rows = [
        {
            "professor_id": str(p["professor_id"]), "professor_name": p["professor_name"],
            "this_week_usd": _m(p["this_week_usd"]), "last_week_usd": _m(p["last_week_usd"]),
            "change_pct": p["change_pct"],
            "billable_usd": _m(p["billable_usd"]), "observed_usd": _m(p["observed_usd"]),
            "groups": [
                {"group_id": g["team_id"], "this_week_usd": _m(g["this_week_usd"]),
                 "last_week_usd": _m(g["last_week_usd"]), "change_pct": g["change_pct"]}
                for g in p["teams"]
            ],
        }
        for p in r["rows"]
    ]
    t = r["totals"]
    return {
        "week_start": r["week_start"], "rows": rows,
        "totals": {"this_week_usd": _m(t["this_week_usd"]), "last_week_usd": _m(t["last_week_usd"]),
                   "change_pct": t["change_pct"]},
        "escalations": r["escalations"],
    }


@router.get("/reports/weekly/summary")
def weekly_summary(scope: ScopeDep, week_start: Optional[date] = None) -> dict:
    """The LLM's short summary of the weekly report (task 7), or text null when there is none.
    Separate from /reports/weekly so the report never waits for the model. Made once per week
    and per department or professor, then reused (app/insight/summary_store.py)."""
    from app.insight.summary_store import weekly_summary_for

    if week_start is None:
        week_start = _last_full_week()
    if week_start.weekday() != 0:
        # one summary per week, so a date can't be used to ask the model again and again
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "week_start must be a Monday")
    me = scope.me
    if me.is_admin:
        audience = "department"
        # An admin of several departments sees them all in one report; a summary is per department.
        owner = next(iter(me.admin_department_ids)) if len(me.admin_department_ids) == 1 else None
    elif me.professor_id:
        audience, owner = "professor", me.professor_id
    else:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only professors and department admins can see weekly reports")
    out = {"week_start": week_start.isoformat(), "text": None, "questions": []}
    if owner is None or week_start + timedelta(days=7) > datetime.now(timezone.utc).date():
        return out  # several departments, or the week isn't over yet: nothing to summarize
    from app.insight.questions import suggested_questions
    from app.insight.summary_store import report_for

    report, team_names = report_for(scope.session, week_start, audience, owner)
    out["questions"] = suggested_questions(report, audience, team_names)  # code, no model: ask the analyst why
    row = weekly_summary_for(scope.session, week_start, audience, owner)
    text = row.text
    scope.session.commit()
    out["text"] = text
    return out


@router.get("/reports/proposals")
def proposals_report(scope: ScopeDep, days: Optional[int] = Query(None)) -> dict:
    """How the review's proposals were received (task 12): per kind, how many were approved,
    rejected, failed or are waiting, the approval rate, how long people take to decide, and the
    latest rejection notes. A department admin sees his departments' proposals (to their
    professors and to the department), a professor his own. days: 30 or 90; none = all time."""
    from app.insight.proposal_stats import proposal_stats

    if days not in (None, 30, 90):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "days must be 30, 90 or left out")
    me = scope.me
    if me.is_admin:
        return proposal_stats(scope.session, department_ids=me.admin_department_ids, days=days)
    if me.professor_id:
        return proposal_stats(scope.session, professor_id=me.professor_id, days=days)
    raise HTTPException(status.HTTP_403_FORBIDDEN, "only professors and department admins can see this report")


@router.get("/reports/billing")
def billing(scope: ScopeDep, period: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
            format: str = Query("json", pattern="^(json|csv)$")):
    try:
        r = _reports(scope).billing_report(_actor(scope.me), period)
    except PermissionDenied as exc:
        raise _forbidden(exc) from None
    if format == "csv":
        return Response(
            rep.billing_report_csv(r), media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="billing-{period}.csv"'},
        )
    return {"period": r["period"], "rows": [_billing_row(x) for x in r["rows"]], "totals": _billing_row(r["totals"])}


@router.get("/reports/trend")
def trend(scope: ScopeDep) -> list[dict]:
    try:
        rows = _reports(scope).trend(_actor(scope.me))
    except PermissionDenied as exc:
        raise _forbidden(exc) from None
    return [{"period": x["period"], **{k: _m(x[k]) for k in ("billable", "observed", "unassigned", "total")}} for x in rows]


# ====================================================================== recent activity
# What a professor sees in "Recent activity": only actions worth a line, in plain words.
# Anything not listed here (syncs, billing fixes, logins) is left out on purpose.
ACTIVITY_TEXT = {
    "access_request.create": "A student asked for access",
    "access_request.approve": "An access request was approved",
    "access_request.reject": "An access request was rejected",
    "key.issue": "A key was issued",
    "key.disable": "A key was disabled",
    "key.revoke": "A key was revoked",
    "pod.launch": "A pod was launched",
    "pod.start": "A pod was started",
    "pod.stop": "A pod was stopped",
    "pod.terminate": "A pod was deleted",
    "pod.stale_warn": "A stopped pod got a warning to save its files",
    "ledger.adjustment": "A top-up or correction was added to the budget",
    "budget.update": "The budget was changed",
    "budget.new_month": "A new month's budget started",
    "member.add": "A member joined the team",
    "member.remove": "A member was removed",
    "member.suspend": "A member was suspended",
    "member.reactivate": "A member was reactivated",
    "group.create": "The team was created",
    "group.rename": "The team was renamed",
    "group.delete": "The team was deleted",
    "escalation.create": "The budget assistant proposed an action",
    "escalation.approve": "A proposal was approved",
    "escalation.reject": "A proposal was rejected",
    "notification.warn": "The team was warned about its budget",
}
ACTIVITY_DAYS = 30  # the default range, and the longest one
ACTIVITY_RANGES = (1, 7, 30)  # the choices on the professor's dashboard: 24 hours, 7 days, 30 days


class ActivityOut(BaseModel):
    id: uuid.UUID
    at: datetime
    text: str
    group_id: Optional[uuid.UUID] = None
    team_name: Optional[str] = None
    by: str  # a person's name, or "the system"


@router.get("/activity", response_model=list[ActivityOut])
def recent_activity(scope: ScopeDep, limit: int = Query(15, ge=1, le=50),
                    days: int = Query(ACTIVITY_DAYS)) -> list[ActivityOut]:
    """The latest things that happened to the professor's own teams in the last `days` days
    (1, 7 or 30), newest first, at most `limit` of them. Professors only: the department admin
    and students get 403."""
    if days not in ACTIVITY_RANGES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"days must be one of {ACTIVITY_RANGES}")
    me = scope.me
    if me.professor_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only professors can see recent activity")
    session = scope.session
    teams = {g.id: g.name for g in session.exec(
        select(Group).where(Group.professor_id == me.professor_id, Group.id.in_(scope.group_ids()))).all()}
    if not teams:
        return []
    gids = [str(g) for g in teams]
    resource_group = {str(r.id): r.group_id for r in session.exec(
        select(IssuedResource).where(IssuedResource.group_id.in_(list(teams)))).all()}
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = session.exec(
        select(AuditLog).where(
            AuditLog.at >= since,
            AuditLog.action.in_(list(ACTIVITY_TEXT)),  # type: ignore[attr-defined]
            or_(
                (AuditLog.target_type == "group") & (AuditLog.target_id.in_(gids)),  # type: ignore[attr-defined]
                (AuditLog.target_type == "issued_resource") & (AuditLog.target_id.in_(list(resource_group))),  # type: ignore[attr-defined]
                AuditLog.details["group_id"].astext.in_(gids),  # type: ignore[index]
            ),
        ).order_by(AuditLog.at.desc()).limit(limit)  # type: ignore[attr-defined]
    ).all()
    actor_ids = {a.actor_id for a in rows if a.actor_id}
    names = {u.id: u.name for u in session.exec(select(User).where(User.id.in_(actor_ids))).all()} if actor_ids else {}  # type: ignore[attr-defined]
    out = []
    for a in rows:
        gid = None
        if a.target_type == "group":
            gid = uuid.UUID(a.target_id)
        elif a.target_type == "issued_resource":
            gid = resource_group.get(a.target_id)
        if gid is None and (a.details or {}).get("group_id"):
            gid = uuid.UUID(str(a.details["group_id"]))
        out.append(ActivityOut(
            id=a.id, at=_utc(a.at), text=ACTIVITY_TEXT[a.action], group_id=gid,
            team_name=teams.get(gid) if gid else None,
            by=names.get(a.actor_id, "someone") if a.actor_id else "the system"))
    return out
