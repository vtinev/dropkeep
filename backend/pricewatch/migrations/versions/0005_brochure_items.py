"""Products read out of brochure PDFs: link them to their brochure and record
each brochure's extraction state."""

import sqlalchemy as sa
from alembic import op

revision = "0005_brochure_items"
down_revision = "0004_web_push"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "brochure_id" not in _columns("promotions"):
        # SQLite cannot add a foreign key to an existing table in place; the
        # ORM model declares it and the application never relies on the
        # database enforcing it (brochure rows are retired, not deleted).
        op.add_column("promotions", sa.Column("brochure_id", sa.Integer(), nullable=True))
        op.create_index("ix_promotions_brochure_id", "promotions", ["brochure_id"])
    existing = _columns("brochures")
    if "items_extracted_at" not in existing:
        op.add_column("brochures", sa.Column("items_extracted_at", sa.DateTime(), nullable=True))
    if "extract_attempts" not in existing:
        op.add_column(
            "brochures",
            sa.Column("extract_attempts", sa.Integer(), nullable=False, server_default="0"),
        )
    if "items_found" not in existing:
        op.add_column("brochures", sa.Column("items_found", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_index("ix_promotions_brochure_id", table_name="promotions")
    op.drop_column("promotions", "brochure_id")
    op.drop_column("brochures", "items_found")
    op.drop_column("brochures", "extract_attempts")
    op.drop_column("brochures", "items_extracted_at")
