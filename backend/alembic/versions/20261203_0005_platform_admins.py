"""platform_admins: a role above departments that enrolls new departments (task 30)

Until now departments existed only in the seed. A platform admin creates a department and
invites its first department admin. The table is a membership table like department_admins.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, Sequence[str], None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "platform_admins",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    # Same rule as every table (migration 0001): the Supabase Data API is off, and RLS with no
    # policy keeps the anon/authenticated roles out even if it is turned back on.
    op.execute("ALTER TABLE platform_admins ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("platform_admins")