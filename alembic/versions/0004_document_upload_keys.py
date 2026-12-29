"""Persist per-owner upload identities without changing existing documents."""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("upload_key", sa.String(64)))
    op.add_column("documents", sa.Column("upload_fingerprint", sa.String(64)))
    op.create_unique_constraint(
        "uq_documents_owner_upload", "documents", ["owner_id", "upload_key"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_documents_owner_upload", "documents", type_="unique")
    op.drop_column("documents", "upload_fingerprint")
    op.drop_column("documents", "upload_key")
