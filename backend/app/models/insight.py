"""Agent escalations, team notifications (A6), the log of every email sent (task 11), the
weekly summaries the LLM wrote (task 7), and who opted out of the weekly emails (task 10)."""

import uuid
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from app.models.base import created_at_field, id_field, json_field


class Escalation(SQLModel, table=True):
    """A proposal from the agent that a human approves or rejects. Never executed
    until approved. recipient_id is a professors.id or a departments.id, depending
    on recipient_type, so it has no foreign key."""

    __tablename__ = "escalations"
    __table_args__ = (
        sa.Index(None, "recipient_type", "recipient_id", "status"),
        sa.Index(None, "kind", "target", "recipient_id", "created_at"),
        sa.CheckConstraint("recipient_type IN ('professor', 'department')", name="recipient_type_valid"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected', 'failed')", name="status_valid"),
    )

    id: uuid.UUID = id_field()
    kind: str = Field(max_length=40)  # propose_pod_stop, propose_key_disable, ...
    target: str = Field(max_length=200)  # pod id, key id, "team-b->team-a" or professor id
    reason: str = Field(sa_type=sa.Text)  # ISSUE / EVIDENCE / PROPOSED ACTION / IF IGNORED
    recipient_type: str = Field(max_length=20)
    recipient_id: uuid.UUID
    group_id: uuid.UUID | None = Field(default=None, foreign_key="groups.id")
    payload: dict[str, Any] = json_field()
    status: str = Field(default="pending", max_length=20, sa_column_kwargs={"server_default": "pending"})
    decided_by: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    decided_at: datetime | None = Field(default=None, sa_type=sa.DateTime(timezone=True))
    note: str = Field(default="", sa_type=sa.Text, sa_column_kwargs={"server_default": ""})
    result: dict[str, Any] | None = Field(default=None, sa_type=sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql"))
    created_at: datetime = created_at_field()


class Notification(SQLModel, table=True):
    """A warning to the members of one group, written by the agent's warn_user tool."""

    __tablename__ = "notifications"
    __table_args__ = (sa.Index(None, "group_id", "created_at"),)

    id: uuid.UUID = id_field()
    group_id: uuid.UUID = Field(foreign_key="groups.id", ondelete="CASCADE")
    message: str = Field(sa_type=sa.Text)
    level: str = Field(default="warning", max_length=20)
    read: bool = Field(default=False, sa_column_kwargs={"server_default": sa.false()})
    created_at: datetime = created_at_field()


class EmailLog(SQLModel, table=True):
    """One row per email the app tried to send: the weekly reports and the test email.
    A failed send stays here with its error, so a missing email can be traced (task 11).
    Supabase's own sign-in emails are not here: Supabase logs those (Authentication > Logs)."""

    __tablename__ = "email_log"
    __table_args__ = (
        sa.Index(None, "kind", "to_email", "created_at"),
        sa.CheckConstraint("status IN ('sent', 'failed')", name="status_valid"),
    )

    id: uuid.UUID = id_field()
    kind: str = Field(max_length=40)  # weekly_professor, weekly_department, test
    to_email: str = Field(max_length=320)
    user_id: uuid.UUID | None = Field(default=None, foreign_key="users.id", ondelete="SET NULL", index=True)
    subject: str = Field(max_length=300)
    status: str = Field(max_length=20)
    attempts: int = Field(default=0)
    error: str | None = Field(default=None, max_length=300)
    created_at: datetime = created_at_field()


class WeeklySummary(SQLModel, table=True):
    """The LLM's summary of one week's report for one department or one professor (task 7).
    Kept so the page and the weekly email reuse one text instead of calling the model each time.
    text is NULL when there is no summary (the number check failed, the model was down, or
    there was no spend); `why` says which, and a failed one is tried again after an hour."""

    __tablename__ = "weekly_summaries"
    __table_args__ = (
        sa.UniqueConstraint("week_start", "audience", "owner_id"),
        sa.CheckConstraint("audience IN ('department', 'professor')", name="audience_valid"),
    )

    id: uuid.UUID = id_field()
    week_start: date = Field(sa_type=sa.Date)  # a Monday
    audience: str = Field(max_length=20)
    owner_id: uuid.UUID  # a departments.id or a professors.id, depending on audience
    text: str | None = Field(default=None, sa_type=sa.Text)
    why: str | None = Field(default=None, max_length=100)
    tokens: int = Field(default=0)
    created_at: datetime = created_at_field()  # when it was written (or last tried)


class EmailOptOut(SQLModel, table=True):
    """Someone who doesn't want one of the weekly emails anymore (task 10). A row means "don't
    send"; turning the email back on deletes the row. Set from the dashboard or from the
    unsubscribe link in the email. Only the weekly emails: invites and password resets always go."""

    __tablename__ = "email_opt_outs"
    __table_args__ = (sa.CheckConstraint("kind IN ('weekly_professor', 'weekly_department')", name="kind_valid"),)

    user_id: uuid.UUID = Field(foreign_key="users.id", primary_key=True, ondelete="CASCADE")
    kind: str = Field(max_length=40, primary_key=True)
    created_at: datetime = created_at_field()
