"""POST /jobs/weekly-email (task 8): send one professor his weekly email. Called by pg_cron on
Mondays, one request per professor (a serverless function has a time limit), like /jobs/agent.
Needs the X-Job-Secret header, like every job endpoint.

    POST /jobs/weekly-email  {"professor_id": "<uuid>"}                      last full week
    POST /jobs/weekly-email  {"professor_id": "<uuid>", "week_start": "2026-11-23"}  a Monday, week over
    POST /jobs/weekly-email  {"professor_id": "<uuid>", "dry_run": true}    build it, send nothing

Answers with what happened:
    sent / failed        the send, as recorded in email_log (a failed one can be sent again)
    already_sent         this week's email went out before: a second call never sends it twice
    nothing_to_report    no spend, no warning and nothing waiting that week
    preview              dry_run: the subject and text, nothing sent or logged
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlmodel import Session, select

from app.core.db import get_session
from app.email.log import send_and_log
from app.email.weekly import professor_weekly
from app.jobs.api import require_job_secret
from app.models import EmailLog, Professor

router = APIRouter(prefix="/jobs", tags=["system"])

KIND_PROFESSOR = "weekly_professor"


def last_full_week(today: date | None = None) -> date:
    """The Monday of the last full week (Monday to Sunday)."""
    today = today or datetime.now(timezone.utc).date()
    return today - timedelta(days=today.weekday() + 7)


class WeeklyEmailIn(BaseModel):
    professor_id: uuid.UUID
    week_start: Optional[date] = None
    dry_run: bool = False


class WeeklyEmailOut(BaseModel):
    status: str  # sent, failed, already_sent, nothing_to_report, preview
    week_start: date
    attempts: int = 0
    error: Optional[str] = None
    subject: Optional[str] = None
    text: Optional[str] = None  # dry_run only


def already_sent(session: Session, kind: str, user_id: uuid.UUID, subject: str, week_start: date) -> bool:
    """True if this email (same kind, person and subject) was sent after the week began."""
    since = datetime.combine(week_start, time.min, tzinfo=timezone.utc)
    return session.exec(
        select(EmailLog.id).where(
            EmailLog.kind == kind, EmailLog.user_id == user_id, EmailLog.subject == subject,
            EmailLog.status == "sent", EmailLog.created_at >= since,
        )
    ).first() is not None


@router.post("/weekly-email", response_model=WeeklyEmailOut, dependencies=[Depends(require_job_secret)])
def weekly_email(body: WeeklyEmailIn, session: Annotated[Session, Depends(get_session)]) -> WeeklyEmailOut:
    week_start = body.week_start or last_full_week()
    if week_start.weekday() != 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "week_start must be a Monday")
    if week_start > last_full_week():
        # A week still going would be summarized from part of its numbers, and that summary is kept.
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That week isn't over yet")
    prof = session.get(Professor, body.professor_id)
    if prof is None or prof.removed_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No current professor with that id")

    email = professor_weekly(session, prof.id, week_start)
    if email is None:
        session.commit()  # keeps a summary made on the way, if any
        return WeeklyEmailOut(status="nothing_to_report", week_start=week_start)
    if body.dry_run:
        session.commit()
        return WeeklyEmailOut(status="preview", week_start=week_start, subject=email.subject, text=email.text)
    if already_sent(session, KIND_PROFESSOR, email.user_id, email.subject, week_start):
        return WeeklyEmailOut(status="already_sent", week_start=week_start, subject=email.subject)

    row = send_and_log(session, kind=KIND_PROFESSOR, to=email.to, subject=email.subject,
                       text=email.text, html=email.html, user_id=email.user_id)
    out = WeeklyEmailOut(status=row.status, week_start=week_start, attempts=row.attempts,
                         error=row.error, subject=email.subject)
    session.commit()
    return out
