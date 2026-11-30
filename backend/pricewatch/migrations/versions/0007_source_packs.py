"""Durable, portable source definitions."""

import sqlalchemy as sa
from alembic import op

revision = "0007_source_packs"
down_revision = "0006_shopping_lists"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("source_packs"):
        return
    op.create_table(
        "source_packs",
        sa.Column("id", sa.String(48), primary_key=True),
        sa.Column("document", sa.JSON(), nullable=False),
        sa.Column("previous", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("source_packs")
