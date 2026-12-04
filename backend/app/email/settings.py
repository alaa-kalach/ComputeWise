"""Who gets the weekly emails (task 10): a setting on each dashboard, and the check the
weekly email job makes before sending.

    GET /me/email-settings   {"weekly_professor": true, "weekly_department": null}
    PUT /me/email-settings   {"weekly_professor": false}

true = gets it, false = opted out, null = not his email (a student, or a professor who is not
a department admin). Each person decides for himself: one department admin opting out doesn't
stop the email to the department's other admins. Every change is in the audit log.
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlmodel import Session

from app.core.audit import write_audit
from app.core.scoping import ScopeDep
from app.models import EmailOptOut

router = APIRouter(tags=["email"])

KINDS = ("weekly_professor", "weekly_department")


def opted_out(session: Session, user_id: uuid.UUID, kind: str) -> bool:
    return session.get(EmailOptOut, (user_id, kind)) is not None


def set_email(session: Session, user_id: uuid.UUID, kind: str, wanted: bool) -> bool:
    """Turn one weekly email on or off for one person. True if this changed anything.
    Adds to the session; the caller commits (and writes the audit entry)."""
    row = session.get(EmailOptOut, (user_id, kind))
    if wanted and row is not None:
        session.delete(row)
        return True
    if not wanted and row is None:
        session.add(EmailOptOut(user_id=user_id, kind=kind))
        return True
    return False


class EmailSettings(BaseModel):
    weekly_professor: Optional[bool] = None
    weekly_department: Optional[bool] = None


def _mine(scope) -> set[str]:
    """The weekly emails this person can get."""
    kinds = set()
    if scope.me.professor_id:
        kinds.add("weekly_professor")
    if scope.me.is_admin:
        kinds.add("weekly_department")
    return kinds


def _current(scope) -> EmailSettings:
    mine = _mine(scope)
    return EmailSettings(**{k: (not opted_out(scope.session, scope.me.id, k)) if k in mine else None for k in KINDS})


@router.get("/me/email-settings", response_model=EmailSettings)
def get_email_settings(scope: ScopeDep) -> EmailSettings:
    return _current(scope)


@router.put("/me/email-settings", response_model=EmailSettings)
def put_email_settings(body: EmailSettings, scope: ScopeDep) -> EmailSettings:
    mine = _mine(scope)
    asked = {k: v for k, v in body.model_dump().items() if v is not None}
    not_mine = sorted(set(asked) - mine)
    if not_mine:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"You don't get this email: {', '.join(not_mine)}")
    changed = {k: v for k, v in asked.items() if set_email(scope.session, scope.me.id, k, v)}
    if changed:
        write_audit(scope.session, scope.me, "email_settings.update", "user", scope.me.id,
                    {"changed": changed, "from": "dashboard"})
    scope.session.commit()
    return _current(scope)
