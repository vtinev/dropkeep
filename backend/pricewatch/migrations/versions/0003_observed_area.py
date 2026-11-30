"""Snapshot area on price observations without inventing historical values."""

import sqlalchemy as sa
from alembic import op

revision = "0003_observed_area"
down_revision = "0002_promo_price_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "area_m2" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("price_points")}:
        op.add_column("price_points", sa.Column("area_m2", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("price_points", "area_m2")
