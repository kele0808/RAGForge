"""Store optional sibling relationships without rewriting existing passages."""

import sqlalchemy as sa

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Legacy rows remain NULL and must never be grouped together.
    op.add_column("chunks", sa.Column("parent_index", sa.Integer()))
    op.add_column("chunks", sa.Column("section_start", sa.Integer()))
    op.add_column("chunks", sa.Column("split_version", sa.String(32)))


def downgrade() -> None:
    for column in ("split_version", "section_start", "parent_index"):
        op.drop_column("chunks", column)
