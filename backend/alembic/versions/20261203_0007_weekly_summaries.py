"""weekly_summaries: the LLM's summary of a week's report, per department or professor (task 7)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-03

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, Sequence[str], None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "weekly_summaries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("week_start", sa.Date(), nullable=False),
        sa.Column("audience", sa.String(length=20), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("why", sa.String(length=100), nullable=True),
        sa.Column("tokens", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("audience IN ('department', 'professor')", name=op.f("ck_weekly_summaries_audience_valid")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_weekly_summaries")),
        sa.UniqueConstraint("week_start", "audience", "owner_id",
                            name=op.f("uq_weekly_summaries_week_start_audience_owner_id")),
    )
    # Same rule as every table (migration 0001): RLS with no policy keeps the Data API out.
    op.execute("ALTER TABLE weekly_summaries ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("weekly_summaries")
