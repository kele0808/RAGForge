"""Index Han pairs on existing rows without blocking ordinary writes during the build."""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # PostgreSQL forbids a concurrent build inside a transaction. An interrupted
    # build can leave an invalid index. Never silently accept it with IF NOT EXISTS.
    with op.get_context().autocommit_block():
        op.execute("""
            CREATE INDEX CONCURRENTLY ix_chunks_han_bigrams_v1
            ON public.chunks USING gin (public.rag_han_bigrams_v1(content))
        """)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY public.ix_chunks_han_bigrams_v1")
