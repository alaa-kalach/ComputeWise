"""weekly_summary_for(): the stored summary of a week, made on first use (task 7).

The page and the weekly email (tasks 8 and 9) both call this, so the model is asked once per
week per department or professor, not on every visit. A missing summary (number check failed,
model down) is stored too, so a model that is down doesn't make every visit wait for its
retries; it is tried again after RETRY_AFTER.

The report is the same one the page shows, built here for the owner alone: a department's
summary sees only that department, a professor's only his own teams.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.insight import models as m
from app.insight.weekly_summary import summarize
from app.insight.wiring import escalation_service, report_service
from app.models import Group, Professor, WeeklySummary

RETRY_AFTER = timedelta(hours=1)


def report_for(session: Session, week_start: date, audience: str, owner_id: uuid.UUID) -> tuple[dict, dict[str, str]]:
    """The week's report as the owner sees it, and the names of the teams in it.
    Also used by the weekly emails (app/email/weekly.py), so the email shows the same numbers."""
    if audience == "department":
        actor = m.Actor(user_id="system", role=m.ROLE_DEPARTMENT_ADMIN, department_id=str(owner_id))
        service = report_service(session, [owner_id])
        groups = session.exec(
            select(Group).join(Professor, Professor.id == Group.professor_id)
            .where(Professor.department_id == owner_id)
        ).all()
    elif audience == "professor":
        prof = session.get(Professor, owner_id)
        if prof is None:
            raise ValueError(f"unknown professor: {owner_id}")
        actor = m.Actor(user_id="system", role=m.ROLE_PROFESSOR, professor_id=str(owner_id))
        service = report_service(session, [prof.department_id])
        groups = session.exec(select(Group).where(Group.professor_id == owner_id)).all()
    else:
        raise ValueError(f"unknown audience: {audience}")
    escalations = escalation_service(session).list_for(actor)
    report = service.weekly_report(actor, week_start, escalations=escalations)
    return report, {str(g.id): g.name for g in groups}


def weekly_summary_for(
    session: Session,
    week_start: date,
    audience: str,
    owner_id: uuid.UUID,
    *,
    llm: Any = None,
    now: datetime | None = None,
) -> WeeklySummary:
    """The stored summary, or a new one. Adds/updates the row; the caller commits."""
    now = now or datetime.now(timezone.utc)
    row = session.exec(
        select(WeeklySummary).where(
            WeeklySummary.week_start == week_start,
            WeeklySummary.audience == audience,
            WeeklySummary.owner_id == owner_id,
        )
    ).first()
    if row is not None and (row.text or now - row.created_at < RETRY_AFTER):
        return row

    report, team_names = report_for(session, week_start, audience, owner_id)
    result = summarize(report, audience, team_names, llm=llm)
    if row is not None:
        row.text, row.why, row.tokens, row.created_at = result.text, result.why, result.tokens, now
        session.add(row)
        session.flush()
        return row
    row = WeeklySummary(week_start=week_start, audience=audience, owner_id=owner_id,
                        text=result.text, why=result.why, tokens=result.tokens, created_at=now)
    try:
        with session.begin_nested():  # two first visits at once: the second one keeps the first's row
            session.add(row)
    except IntegrityError:
        return session.exec(
            select(WeeklySummary).where(
                WeeklySummary.week_start == week_start,
                WeeklySummary.audience == audience,
                WeeklySummary.owner_id == owner_id,
            )
        ).one()
    return row
