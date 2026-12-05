"""Platform endpoints (task 30): the platform admin enrolls departments.

    GET  /platform/departments                 every department, its admins and professor count
    POST /platform/departments                 create a department and invite its first admin
    POST /platform/departments/{id}/admins     add another admin to a department
    DELETE /platform/departments/{id}/admins/{user_id}   remove an admin (never the last one)
    POST   /platform/departments/{id}/admins/{user_id}/invite   resend the invite to one who never signed in
    PATCH  /platform/departments/{id}          rename a department
    DELETE /platform/departments/{id}          delete a department that never got started

A department can be deleted only while it is empty: no professors (current or removed) and no
department-owned provider accounts. Budgets, the ledger and billing hang off its professors and
accounts, so once it has either, deleting it would orphan money history; the endpoint refuses
with 409 instead. Deleting is meant for a department created by mistake or with a typo.

Only a platform admin may call these (403 for everyone else). He sets departments up and nothing
more: these endpoints return names and emails of department admins, never professors, groups,
budgets or spend, and the scoping layer gives him no department's data unless he also holds
another role. Nobody becomes a platform admin through the API: see scripts/platform_admin.py.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func
from sqlmodel import Session, select

from app.core.audit import write_audit
from app.core.invite import send_invite, send_sign_in_link
from app.core.people import refresh_unused_account
from app.core.scoping import ScopeDep
from app.models import (
    Department,
    DepartmentAdmin,
    Escalation,
    OwnerType,
    Professor,
    ProviderCredential,
    User,
    WeeklySummary,
)

router = APIRouter(prefix="/platform", tags=["platform"])

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ====================================================================== API models
class PersonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=320)
    name: str = Field(min_length=1, max_length=200)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL.match(v):
            raise ValueError("not a valid email address")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name is empty")
        return v


def _clean_department_name(v: str) -> str:
    v = " ".join(v.split())
    if not v:
        raise ValueError("name is empty")
    return v


class DepartmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    admin: PersonIn

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _clean_department_name(v)


class DepartmentRenameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _clean_department_name(v)


class AdminOut(BaseModel):
    user_id: uuid.UUID
    name: str
    email: str
    signed_in: bool  # False until he first signs in (the invite is still open)


class DepartmentOut(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    admins: list[AdminOut]
    professor_count: int
    # True while the department is empty (no professors ever, no department accounts), so it
    # can still be deleted. The page hides the Delete button otherwise.
    deletable: bool


class AdminAddedOut(AdminOut):
    invited: bool  # the Supabase invite was sent


class InviteResentOut(BaseModel):
    email: str


class DepartmentCreatedOut(DepartmentOut):
    invited: bool


# ====================================================================== helpers
def _require_platform_admin(scope) -> None:
    if not scope.me.is_platform_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a platform admin enrolls departments")


def _out(session: Session, dept: Department) -> DepartmentOut:
    admins = session.exec(
        select(User).join(DepartmentAdmin, DepartmentAdmin.user_id == User.id)
        .where(DepartmentAdmin.department_id == dept.id).order_by(User.name)
    ).all()
    professors = session.exec(
        select(func.count()).select_from(Professor)
        .where(Professor.department_id == dept.id, Professor.removed_at.is_(None))  # type: ignore[union-attr]
    ).one()
    return DepartmentOut(
        id=dept.id, name=dept.name, created_at=dept.created_at, professor_count=int(professors),
        deletable=_why_not_deletable(session, dept) is None,
        admins=[AdminOut(user_id=u.id, name=u.name, email=u.email, signed_in=u.auth_id is not None) for u in admins],
    )


def _why_not_deletable(session: Session, dept: Department) -> str | None:
    """None if the department is empty and may be deleted, else the reason it may not.
    Removed professors count too: their groups' ledger history still points at them."""
    any_professor = session.exec(select(Professor.id).where(Professor.department_id == dept.id).limit(1)).first()
    if any_professor is not None:
        return "It has (or had) professors, so its budgets and billing history depend on it"
    any_account = session.exec(
        select(ProviderCredential.id).where(ProviderCredential.owner_type == OwnerType.department,
                                            ProviderCredential.owner_id == dept.id).limit(1)
    ).first()
    if any_account is not None:
        return "It has OpenRouter or RunPod accounts of its own"
    return None


def _get_department(session: Session, department_id: uuid.UUID) -> Department:
    dept = session.get(Department, department_id)
    if dept is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Department not found")
    return dept


def _make_admin(session: Session, scope, dept: Department, person: PersonIn) -> tuple[User, bool]:
    """Find or create the user, make him admin of dept, and invite him if he never signed in."""
    user = session.exec(select(User).where(func.lower(User.email) == person.email)).first()
    if user is None:
        user = User(name=person.name, email=person.email)
        session.add(user)
        session.flush()
    elif session.get(DepartmentAdmin, (dept.id, user.id)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Already an admin of this department")
    else:
        refresh_unused_account(session, user, person.name)  # an old, unused row: take the new name
    session.add(DepartmentAdmin(department_id=dept.id, user_id=user.id))
    session.flush()
    invited = send_invite(user.email) if user.auth_id is None else False
    write_audit(session, scope.me, "department.add_admin", "department", dept.id,
                {"user_id": user.id, "email": user.email, "invited": invited})
    return user, invited


# ====================================================================== endpoints
@router.get("/departments", response_model=list[DepartmentOut])
def list_departments(scope: ScopeDep) -> list[DepartmentOut]:
    _require_platform_admin(scope)
    depts = scope.session.exec(select(Department).order_by(Department.name)).all()
    return [_out(scope.session, d) for d in depts]


@router.post("/departments", response_model=DepartmentCreatedOut, status_code=status.HTTP_201_CREATED)
def create_department(body: DepartmentIn, scope: ScopeDep) -> DepartmentCreatedOut:
    _require_platform_admin(scope)
    session = scope.session
    taken = session.exec(select(Department).where(func.lower(Department.name) == body.name.lower())).first()
    if taken is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "A department with this name already exists")
    dept = Department(name=body.name)
    session.add(dept)
    session.flush()
    write_audit(session, scope.me, "department.create", "department", dept.id, {"name": dept.name})
    _, invited = _make_admin(session, scope, dept, body.admin)
    session.commit()
    return DepartmentCreatedOut(**_out(session, dept).model_dump(), invited=invited)


@router.post("/departments/{department_id}/admins", response_model=AdminAddedOut,
             status_code=status.HTTP_201_CREATED)
def add_department_admin(department_id: uuid.UUID, body: PersonIn, scope: ScopeDep) -> AdminAddedOut:
    _require_platform_admin(scope)
    session = scope.session
    dept = _get_department(session, department_id)
    user, invited = _make_admin(session, scope, dept, body)
    session.commit()
    return AdminAddedOut(user_id=user.id, name=user.name, email=user.email,
                         signed_in=user.auth_id is not None, invited=invited)

@router.patch("/departments/{department_id}", response_model=DepartmentOut)
def rename_department(department_id: uuid.UUID, body: DepartmentRenameIn, scope: ScopeDep) -> DepartmentOut:
    _require_platform_admin(scope)
    session = scope.session
    dept = _get_department(session, department_id)
    if body.name != dept.name:
        taken = session.exec(
            select(Department).where(func.lower(Department.name) == body.name.lower(), Department.id != dept.id)
        ).first()
        if taken is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "A department with this name already exists")
        write_audit(session, scope.me, "department.rename", "department", dept.id,
                    {"from": dept.name, "to": body.name})
        dept.name = body.name
        session.add(dept)
        session.commit()
        session.refresh(dept)
    return _out(session, dept)


@router.delete("/departments/{department_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_department(department_id: uuid.UUID, scope: ScopeDep) -> Response:
    _require_platform_admin(scope)
    session = scope.session
    dept = _get_department(session, department_id)
    why = _why_not_deletable(session, dept)
    if why is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{dept.name} can't be deleted. {why}.")
    # Rows that point at the department without a foreign key. An empty department should have
    # none, but leave nothing dangling. Admins go with the department (ON DELETE CASCADE); the
    # users themselves stay, since they may hold other roles.
    for esc in session.exec(select(Escalation).where(Escalation.recipient_type == "department",
                                                     Escalation.recipient_id == dept.id)).all():
        session.delete(esc)
    for summary in session.exec(select(WeeklySummary).where(WeeklySummary.audience == "department",
                                                            WeeklySummary.owner_id == dept.id)).all():
        session.delete(summary)
    for admin in session.exec(select(DepartmentAdmin).where(DepartmentAdmin.department_id == dept.id)).all():
        session.delete(admin)
    write_audit(session, scope.me, "department.delete", "department", dept.id, {"name": dept.name})
    session.delete(dept)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/departments/{department_id}/admins/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_department_admin(department_id: uuid.UUID, user_id: uuid.UUID, scope: ScopeDep) -> Response:
    """Take the admin role away, e.g. when he leaves. His user account stays: he may also be a
    professor or a student. The last admin can't be removed: add his replacement first, so the
    department always has someone who can run it. Roles are read per request, so he loses
    access on his next call."""
    _require_platform_admin(scope)
    session = scope.session
    dept = _get_department(session, department_id)
    membership = session.get(DepartmentAdmin, (dept.id, user_id))
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not an admin of this department")
    admins = session.exec(
        select(func.count()).select_from(DepartmentAdmin).where(DepartmentAdmin.department_id == dept.id)
    ).one()
    if int(admins) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "This is the department's only admin. Add another admin first, then remove this one.")
    user = session.get(User, user_id)
    write_audit(session, scope.me, "department.remove_admin", "department", dept.id,
                {"user_id": user_id, "email": user.email if user else None})
    session.delete(membership)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/departments/{department_id}/admins/{user_id}/invite", response_model=InviteResentOut)
def resend_admin_invite(department_id: uuid.UUID, user_id: uuid.UUID, scope: ScopeDep) -> InviteResentOut:
    """For an admin still marked Invited: his invite expired, got lost, or was never sent (no
    Supabase server key at the time). First try a normal invite, which works if he has no
    Supabase account yet; if Supabase refuses because the account exists, send him a
    set-your-password link instead. 502 if neither email could be sent."""
    _require_platform_admin(scope)
    session = scope.session
    dept = _get_department(session, department_id)
    if session.get(DepartmentAdmin, (dept.id, user_id)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not an admin of this department")
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not an admin of this department")
    if user.auth_id is not None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{user.name} has already signed in. If he forgot his password, he can reset it "
                            "from the sign-in page.")
    sent = send_invite(user.email) or send_sign_in_link(user.email)
    write_audit(session, scope.me, "department.resend_invite", "department", dept.id,
                {"user_id": user.id, "email": user.email, "sent": sent})
    session.commit()
    if not sent:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                            "The email couldn't be sent. Check the Supabase server key and email settings, "
                            "or invite him from the Supabase dashboard (Authentication > Users).")
    return InviteResentOut(email=user.email)
