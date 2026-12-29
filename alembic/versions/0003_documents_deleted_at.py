"""Record soft deletion independently of document processing status."""

import sqlalchemy as sa

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing documents remain visible under the original owner/status rules.
    op.add_column(
        "documents", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    # Dropping live tombstones would silently expose deleted documents.
    # Hold the lock through DROP, also when emitting an offline SQL script.
    op.execute("LOCK TABLE documents IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM documents WHERE deleted_at IS NOT NULL) THEN
                RAISE EXCEPTION 'Cannot drop deleted_at while soft-deleted documents exist';
            END IF;
        END
        $$
    """)
    op.drop_column("documents", "deleted_at")
