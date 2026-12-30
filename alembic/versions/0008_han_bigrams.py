"""Freeze the Han ranges and overlapping pair semantics for existing data."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Zip each Han run with its one-character shift. Discard the padded end
    # rather than crossing separators or repeatedly slicing a multibyte string.
    # Regex extraction costs far more than a scalar operator. Account for
    # this when the planner weighs a sequential scan against a bitmap scan.
    op.execute("""
        CREATE FUNCTION public.rag_han_bigrams_v1(body text)
        RETURNS tsvector LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE COST 3000
        SET search_path = pg_catalog
        AS $$
            SELECT array_to_tsvector(ARRAY(
                SELECT a || b
                FROM regexp_matches(body COLLATE "C", '[㐀-䶿一-鿿]+', 'g') AS m
                CROSS JOIN LATERAL unnest(
                    string_to_array(m[1], NULL),
                    string_to_array(substr(m[1], 2), NULL)
                ) AS pairs(a, b)
                WHERE b IS NOT NULL
            ))
        $$
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION public.rag_han_bigrams_v1(text)")
