"""groups.archived_at: a professor deletes a team by archiving it

The ledger is append-only (D8) and points at the team, so the row stays. Its name becomes
free again: the unique (professor_id, name) constraint now covers only teams not deleted.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-05

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: Union[str, Sequence[str], None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("groups", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint("uq_groups_professor_id_name", "groups", type_="unique")
    op.create_index(
        "uq_groups_professor_id_name_live", "groups", ["professor_id", "name"],
        unique=True, postgresql_where=sa.text("archived_at IS NULL"),
    )


def downgrade() -> None:
    # Fails if a deleted team and a live one share a name; rename one first.
    op.drop_index("uq_groups_professor_id_name_live", table_name="groups")
    op.create_unique_constraint("uq_groups_professor_id_name", "groups", ["professor_id", "name"])
    op.drop_column("groups", "archived_at")
