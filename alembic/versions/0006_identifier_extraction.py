"""Freeze ticket extraction independently of mutable application code."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The C collation keeps ASCII ranges and case conversion locale-independent.
    op.execute("""
        CREATE FUNCTION public.rag_identifiers_v1(body text)
        RETURNS text[] LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
        SET search_path = pg_catalog
        AS $$
            SELECT ARRAY(
                SELECT upper(m[1] COLLATE "C")
                FROM regexp_matches(
                    body COLLATE "C",
                    '(?<![A-Za-z0-9_-])([A-Za-z]+-[0-9]+)(?![A-Za-z0-9_-]|[.][A-Za-z0-9])',
                    'g'
                ) AS m
            )
        $$
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION public.rag_identifiers_v1(text)")
