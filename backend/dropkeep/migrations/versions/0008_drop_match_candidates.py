"""Drop match_candidates table now that product matching is automatic."""

import sqlalchemy as sa
from alembic import op

revision = "0008_drop_match_candidates"
down_revision = "0007_source_packs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("match_candidates"):
        op.drop_table("match_candidates")


def downgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("match_candidates"):
        op.create_table(
            "match_candidates",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column(
                "offer_id",
                sa.Integer,
                sa.ForeignKey("offers.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "product_id",
                sa.Integer,
                sa.ForeignKey("products.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("similarity", sa.Float, nullable=False, server_default="0.0"),
            sa.Column("verdict", sa.String(32), nullable=True),
            sa.Column("reason", sa.Text, nullable=True),
            sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.UniqueConstraint("offer_id", "product_id", name="uq_match_offer_product"),
        )
        op.create_index("ix_match_candidates_offer_id", "match_candidates", ["offer_id"])
        op.create_index("ix_match_candidates_product_id", "match_candidates", ["product_id"])
        op.create_index("ix_match_candidates_status", "match_candidates", ["status"])
