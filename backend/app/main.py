"""FastAPI app. Each area adds its router below."""

import uuid

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlmodel import select

from app.access import credentials, department, groups, keys, platform, pods, requests
from app.analyst import api as analyst_api
from app.budget import api as budget_api
from app.jobs import api as jobs_api
from app.core.auth import Role
from app.core.config import get_settings
from app.core.scoping import ScopeDep
from app.email import api as email_api
from app.email import settings as email_settings
from app.email import unsubscribe as email_unsubscribe
from app.insight import api as insight_api
from app.jobs import agent as agent_job
from app.models import Group, GroupMember, MemberStatus, Professor, User

app = FastAPI(title="ComputeWise API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok"}


class MembershipOut(BaseModel):
    group_id: uuid.UUID
    group_name: str
    professor_id: uuid.UUID
    professor_name: str  # so a student in several professors' teams sees whose each one is
    status: MemberStatus


class MeOut(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    role: Role  # primary role: picks the default dashboard
    roles: list[Role]  # every role held; an admin who is also a professor gets both views
    department_ids: list[uuid.UUID]
    professor_id: uuid.UUID | None
    memberships: list[MembershipOut]


@app.get("/me", response_model=MeOut, tags=["auth"])
def me(scope: ScopeDep) -> MeOut:
    """Who am I? The frontend calls this after login to pick the layout for the role."""
    rows = scope.session.exec(
        select(GroupMember, Group, User.name)
        .join(Group, Group.id == GroupMember.group_id)
        .join(Professor, Professor.id == Group.professor_id)
        .join(User, User.id == Professor.user_id)
        .where(GroupMember.user_id == scope.me.id, Group.archived_at.is_(None))  # type: ignore[union-attr]
        .order_by(Group.name)
    ).all()
    u = scope.me.user
    return MeOut(
        id=u.id,
        name=u.name,
        email=u.email,
        role=scope.me.role,
        roles=sorted(scope.me.roles, key=lambda r: list(Role).index(r)),
        department_ids=sorted(scope.me.department_ids),
        professor_id=scope.me.professor_id,
        memberships=[
            MembershipOut(group_id=g.id, group_name=g.name, professor_id=g.professor_id,
                          professor_name=prof_name, status=m.status)
            for m, g, prof_name in rows
        ],
    )


app.include_router(groups.router)
app.include_router(credentials.router)
app.include_router(requests.router)
app.include_router(pods.router)
app.include_router(keys.router)
app.include_router(department.router)
app.include_router(department.sync_router)
app.include_router(platform.router)
app.include_router(budget_api.router)
app.include_router(jobs_api.router)
app.include_router(agent_job.router)
app.include_router(insight_api.router)
app.include_router(analyst_api.router)
app.include_router(email_api.router)
app.include_router(email_settings.router)
app.include_router(email_unsubscribe.router)