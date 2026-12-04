"""POST /jobs/weekly-email: send one professor (task 8) or one department (task 9) its weekly
email. Called by pg_cron on Mondays, one request per professor and one per department (a
serverless function has a time limit), like /jobs/agent. Needs the X-Job-Secret header.

    POST /jobs/weekly-email  {"professor_id": "<uuid>"}                      last full week
    POST /jobs/weekly-email  {"department_id": "<uuid>"}                     one email per admin
    POST /jobs/weekly-email  {"professor_id": "<uuid>", "week_start": "2026-11-23"}  a Monday, week over
    POST /jobs/weekly-email  {"department_id": "<uuid>", "dry_run": true}    build it, send nothing

Answers with what happened (for a department, over all its admins; `emails` has each one):
    sent / failed        the sends, as recorded in email_log (a failed one can be sent again)
    already_sent         this week's email went out before: a second call never sends it twice
    opted_out            he (or every admin of the department) turned this email off (task 10);
                         in a department, only the admins who opted out are skipped
    nothing_to_report    no spend, no warning and nothing waiting that week
    preview              dry_run: the subject and text, nothing sent or logged
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, model_validator
from sqlmodel import Session, select

from app.core.db import get_session
from app.email.log import send_and_log
from app.email.weekly import WeeklyEmail, department_weekly, professor_weekly
from app.jobs.api import require_job_secret
from app.email.settings import opted_out
from app.models import Department, DepartmentAdmin, EmailLog, Professor

router = APIRouter(prefix="/jobs", tags=["system"])

KIND_PROFESSOR = "weekly_professor"
KIND_DEPARTMENT = "weekly_department"


def last_full_week(today: date | None = None) -> date:
    """The Monday of the last full week (Monday to Sunday)."""
    today = today or datetime.now(timezone.utc).date()
    return today - timedelta(days=today.weekday() + 7)


class WeeklyEmailIn(BaseModel):
    professor_id: Optional[uuid.UUID] = None
    department_id: Optional[uuid.UUID] = None
    week_start: Optional[date] = None
    dry_run: bool = False

    @model_validator(mode="after")
    def _exactly_one(self) -> "WeeklyEmailIn":
        if (self.professor_id is None) == (self.department_id is None):
            raise ValueError("give exactly one of professor_id or department_id")
        return self


class OneEmailOut(BaseModel):
    status: str  # sent, failed, already_sent, opted_out
    attempts: int = 0
    error: Optional[str] = None


class WeeklyEmailOut(BaseModel):
    status: str  # sent, failed, already_sent, opted_out, nothing_to_report, preview
    week_start: date
    attempts: int = 0
    error: Optional[str] = None
    subject: Optional[str] = None
    text: Optional[str] = None  # dry_run only (a department's: its first admin's)
    emails: list[OneEmailOut] = []  # one per person written to


def already_sent(session: Session, kind: str, user_id: uuid.UUID, subject: str, week_start: date) -> bool:
    """True if this email (same kind, person and subject) was sent after the week began."""
    since = datetime.combine(week_start, time.min, tzinfo=timezone.utc)
    return session.exec(
        select(EmailLog.id).where(
            EmailLog.kind == kind, EmailLog.user_id == user_id, EmailLog.subject == subject,
            EmailLog.status == "sent", EmailLog.created_at >= since,
        )
    ).first() is not None


def _send_each(session: Session, kind: str, emails: list[WeeklyEmail], week_start: date) -> list[OneEmailOut]:
    results = []
    for email in emails:
        if already_sent(session, kind, email.user_id, email.subject, week_start):
            results.append(OneEmailOut(status="already_sent"))
            continue
        row = send_and_log(session, kind=kind, to=email.to, subject=email.subject,
                           text=email.text, html=email.html, user_id=email.user_id)
        results.append(OneEmailOut(status=row.status, attempts=row.attempts, error=row.error))
        session.commit()  # each send is kept, even if a later one breaks
    return results


def _overall(results: list[OneEmailOut]) -> str:
    if any(r.status == "failed" for r in results):
        return "failed"
    if any(r.status == "sent" for r in results):
        return "sent"
    if any(r.status == "already_sent" for r in results):
        return "already_sent"
    return "opted_out"


@router.post("/weekly-email", response_model=WeeklyEmailOut, dependencies=[Depends(require_job_secret)])
def weekly_email(body: WeeklyEmailIn, session: Annotated[Session, Depends(get_session)]) -> WeeklyEmailOut:
    week_start = body.week_start or last_full_week()
    if week_start.weekday() != 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "week_start must be a Monday")
    if week_start > last_full_week():
        # A week still going would be summarized from part of its numbers, and that summary is kept.
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That week isn't over yet")

    skipped: list[OneEmailOut] = []
    if body.professor_id is not None:
        prof = session.get(Professor, body.professor_id)
        if prof is None or prof.removed_at is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No current professor with that id")
        if opted_out(session, prof.user_id, KIND_PROFESSOR):  # checked first: no model call for him
            return WeeklyEmailOut(status="opted_out", week_start=week_start, emails=[OneEmailOut(status="opted_out")])
        kind, one = KIND_PROFESSOR, professor_weekly(session, prof.id, week_start)
        emails = [one] if one else []
    else:
        if session.get(Department, body.department_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No department with that id")
        admins = session.exec(select(DepartmentAdmin.user_id).where(DepartmentAdmin.department_id == body.department_id)).all()
        out = {a for a in admins if opted_out(session, a, KIND_DEPARTMENT)}
        if admins and out == set(admins):  # nobody wants it: no model call either
            return WeeklyEmailOut(status="opted_out", week_start=week_start,
                                  emails=[OneEmailOut(status="opted_out") for _ in admins])
        kind, emails = KIND_DEPARTMENT, department_weekly(session, body.department_id, week_start)
        skipped = [OneEmailOut(status="opted_out") for e in emails if e.user_id in out]
        emails = [e for e in emails if e.user_id not in out]

    session.commit()  # keeps a summary made on the way, whatever happens next
    if not emails:
        return WeeklyEmailOut(status="nothing_to_report", week_start=week_start)
    subject = emails[0].subject
    if body.dry_run:
        return WeeklyEmailOut(status="preview", week_start=week_start, subject=subject, text=emails[0].text)

    results = _send_each(session, kind, emails, week_start) + skipped
    first_failed = next((r for r in results if r.status == "failed"), None)
    return WeeklyEmailOut(
        status=_overall(results), week_start=week_start, subject=subject, emails=results,
        attempts=sum(r.attempts for r in results), error=first_failed.error if first_failed else None,
    )
