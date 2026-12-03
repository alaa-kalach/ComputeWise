"""Platform endpoints (task 30): the platform admin enrolls departments.

    GET  /platform/departments                 every department, its admins and professor count
    POST /platform/departments                 create a department and invite its first admin
    POST /platform/departments/{id}/admins     add another admin to a department

Only a platform admin may call these (403 for everyone else). He sets departments up and nothing
more: these endpoints return names and emails of department admins, never professors, groups,
budgets or spend, and the scoping layer gives him no department's data unless he also holds
another role. Nobody becomes a platform admin through the API: see scripts/platform_admin.py.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func
from sqlmodel import Session, select

from app.core.audit import write_audit
from app.core.invite import send_invite
from app.core.scoping import ScopeDep
from app.models import Department, DepartmentAdmin, Professor, User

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


class DepartmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    admin: PersonIn

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("name is empty")
        return v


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


class AdminAddedOut(AdminOut):
    invited: bool  # the Supabase invite was sent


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
        admins=[AdminOut(user_id=u.id, name=u.name, email=u.email, signed_in=u.auth_id is not None) for u in admins],
    )


def _make_admin(session: Session, scope, dept: Department, person: PersonIn) -> tuple[User, bool]:
    """Find or create the user, make him admin of dept, and invite him if he never signed in."""
    user = session.exec(select(User).where(func.lower(User.email) == person.email)).first()
    if user is None:
        user = User(name=person.name, email=person.email)
        session.add(user)
        session.flush()
    elif session.get(DepartmentAdmin, (dept.id, user.id)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Already an admin of this department")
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
    dept = session.get(Department, department_id)
    if dept is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Department not found")
    user, invited = _make_admin(session, scope, dept, body)
    session.commit()
    return AdminAddedOut(user_id=user.id, name=user.name, email=user.email,
                         signed_in=user.auth_id is not None, invited=invited)