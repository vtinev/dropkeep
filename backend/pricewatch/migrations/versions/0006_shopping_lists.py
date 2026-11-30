"""Shopping lists filled from promotions, offers, products or by hand."""

import sqlalchemy as sa
from alembic import op

revision = "0006_shopping_lists"
down_revision = "0005_brochure_items"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("shopping_lists"):
        op.create_table(
            "shopping_lists",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("position", sa.Integer, nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )
        op.create_index("ix_shopping_lists_created_at", "shopping_lists", ["created_at"])
    if not inspector.has_table("shopping_list_items"):
        op.create_table(
            "shopping_list_items",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column(
                "list_id",
                sa.Integer,
                sa.ForeignKey("shopping_lists.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("kind", sa.String(16), nullable=False, server_default="custom"),
            sa.Column("ref_id", sa.Integer, nullable=True),
            sa.Column("title", sa.String(512), nullable=False),
            sa.Column("store", sa.String(128), nullable=True),
            sa.Column("chain", sa.String(48), nullable=True),
            sa.Column("url", sa.String(1024), nullable=True),
            sa.Column("image_url", sa.String(1024), nullable=True),
            sa.Column("price_eur", sa.Float, nullable=True),
            sa.Column("old_price_eur", sa.Float, nullable=True),
            sa.Column("unit", sa.String(64), nullable=True),
            sa.Column("valid_to", sa.Date, nullable=True),
            sa.Column("quantity", sa.Integer, nullable=False, server_default="1"),
            sa.Column("checked", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("note", sa.String(512), nullable=True),
            sa.Column("position", sa.Integer, nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )
        op.create_index("ix_shopping_list_items_list_id", "shopping_list_items", ["list_id"])
        op.create_index("ix_shopping_list_items_created_at", "shopping_list_items", ["created_at"])
        op.create_index("ix_shopping_list_items_ref", "shopping_list_items", ["kind", "ref_id"])


def downgrade() -> None:
    op.drop_table("shopping_list_items")
    op.drop_table("shopping_lists")
