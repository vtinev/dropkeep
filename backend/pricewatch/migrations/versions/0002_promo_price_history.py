"""Track promotion prices over time (fake-discount checks).

Revision ID: 0002_promo_price_history
Revises: 0001_initial
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_promo_price_history"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The baseline builds the current models, so on a database it just created
    # this table may already exist.
    if sa.inspect(op.get_bind()).has_table("promo_price_history"):
        return
    op.create_table(
        "promo_price_history",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("chain", sa.String(48), nullable=False),
        sa.Column("product_key", sa.String(520), nullable=False),
        sa.Column("price_eur", sa.Float, nullable=False),
        sa.Column("old_price_eur", sa.Float, nullable=True),
        sa.Column("first_seen", sa.Date, nullable=False),
        sa.Column("last_seen", sa.Date, nullable=False),
    )
    op.create_index("ix_promo_price_history_last_seen", "promo_price_history", ["last_seen"])
    op.create_index(
        "ix_promo_history_product", "promo_price_history", ["chain", "product_key", "last_seen"]
    )
    op.execute(SEED_SQL)


# Seed from the offers already collected, so insights start with what we have.
# A title listed at several prices is several products; leave it out (see
# promos.history.record).
SEED_SQL = """
    INSERT INTO promo_price_history
        (chain, product_key, price_eur, old_price_eur, first_seen, last_seen)
    SELECT chain,
           normalized_title || CASE WHEN loyalty IS NULL THEN '' ELSE ' #card' END,
           MIN(price_eur), MIN(old_price_eur), MIN(DATE(first_seen_at)), MAX(DATE(last_seen_at))
    FROM promotions
    WHERE price_eur IS NOT NULL AND normalized_title != ''
    GROUP BY chain, normalized_title, loyalty IS NULL
    HAVING COUNT(DISTINCT price_eur) = 1
       AND COUNT(DISTINCT COALESCE(old_price_eur, -1)) = 1
"""


def downgrade() -> None:
    op.drop_table("promo_price_history")
