"""Organisation and roles: Department -> Professors -> Groups -> Users.

Roles are membership tables, not a column on users. A user is a department admin if
they appear in department_admins, a professor if they appear in professors, and a
regular user otherwise. Groups are how a professor organises users, not a fourth role.
"""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from app.models.base import MemberStatus, created_at_field, enum_type, id_field


class Department(SQLModel, table=True):
    __tablename__ = "departments"

    id: uuid.UUID = id_field()
    name: str = Field(max_length=200, unique=True)
    created_at: datetime = created_at_field()


class User(SQLModel, table=True):
    __tablename__ = "users"

    id: uuid.UUID = id_field()
    name: str = Field(max_length=200)
    email: str = Field(max_length=320, unique=True)
    # Supabase auth.users.id. Nullable so seeded users exist before they first log in;
    # A2 links it on first login by email.
    auth_id: uuid.UUID | None = Field(default=None, unique=True)
    created_at: datetime = created_at_field()


class DepartmentAdmin(SQLModel, table=True):
    __tablename__ = "department_admins"

    department_id: uuid.UUID = Field(foreign_key="departments.id", primary_key=True, ondelete="CASCADE")
    user_id: uuid.UUID = Field(foreign_key="users.id", primary_key=True, ondelete="CASCADE")
    created_at: datetime = created_at_field()


class PlatformAdmin(SQLModel, table=True):
    """Platform admin (task 30): one level above departments. He only enrolls departments and
    invites their first admin. He sees no department's professors, groups, budgets or spend
    unless he ALSO holds one of the other roles. Nobody becomes one through the API: the first
    one is added with `python -m scripts.platform_admin <email>` (migration 0005)."""

    __tablename__ = "platform_admins"

    user_id: uuid.UUID = Field(foreign_key="users.id", primary_key=True, ondelete="CASCADE")
    created_at: datetime = created_at_field()


class Professor(SQLModel, table=True):
    __tablename__ = "professors"

    id: uuid.UUID = id_field()
    department_id: uuid.UUID = Field(foreign_key="departments.id", index=True)
    user_id: uuid.UUID = Field(foreign_key="users.id", unique=True)
    created_at: datetime = created_at_field()
    # Added in migration 0003 (A10): set when the department removes him. The row stays so
    # his groups' ledger history keeps pointing somewhere; he no longer has the professor
    # role. Adding him again clears it.
    removed_at: datetime | None = Field(default=None, sa_type=sa.DateTime(timezone=True))


class Group(SQLModel, table=True):
    __tablename__ = "groups"
    # A name is unique among a professor's teams that aren't deleted (migration 0009), so a
    # deleted team's name can be used again.
    __table_args__ = (
        sa.Index(
            "uq_groups_professor_id_name_live", "professor_id", "name",
            unique=True, postgresql_where=sa.text("archived_at IS NULL"),
        ),
    )

    id: uuid.UUID = id_field()
    professor_id: uuid.UUID = Field(foreign_key="professors.id", index=True)
    name: str = Field(max_length=200)
    created_at: datetime = created_at_field()
    # Added in migration 0009: set when the professor deletes the team. The row stays so the
    # ledger, keys and pods it had keep pointing somewhere (the ledger is append-only, D8).
    archived_at: datetime | None = Field(default=None, sa_type=sa.DateTime(timezone=True))


class GroupMember(SQLModel, table=True):
    __tablename__ = "group_members"

    group_id: uuid.UUID = Field(foreign_key="groups.id", primary_key=True, ondelete="CASCADE")
    user_id: uuid.UUID = Field(foreign_key="users.id", primary_key=True, ondelete="CASCADE", index=True)
    # Added to the design: a professor suspends a user in HIS groups only, because the
    # same user may also belong to another professor's groups (A5).
    status: MemberStatus = Field(
        default=MemberStatus.active,
        sa_type=enum_type(MemberStatus),
        sa_column_kwargs={"server_default": MemberStatus.active.value},
    )
    created_at: datetime = created_at_field()