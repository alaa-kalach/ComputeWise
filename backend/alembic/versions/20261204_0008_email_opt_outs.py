"""email_opt_outs: who doesn't want a weekly email anymore (task 10)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-04

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, Sequence[str], None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "email_opt_outs",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('weekly_professor', 'weekly_department')", name=op.f("ck_email_opt_outs_kind_valid")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_email_opt_outs_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "kind", name=op.f("pk_email_opt_outs")),
    )
    # Same rule as every table (migration 0001): RLS with no policy keeps the Data API out.
    op.execute("ALTER TABLE email_opt_outs ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("email_opt_outs")
