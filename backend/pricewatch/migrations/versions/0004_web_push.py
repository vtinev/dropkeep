"""Independent durable browser push deliveries."""

import sqlalchemy as sa
from alembic import op

revision = "0004_web_push"
down_revision = "0003_observed_area"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("push_subscriptions"):
        op.create_table(
            "push_subscriptions",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("endpoint", sa.String(2048), nullable=False, unique=True),
            sa.Column("keys", sa.JSON, nullable=False),
            sa.Column("after_notification_id", sa.Integer, nullable=False),
            sa.Column("created_at", sa.DateTime, nullable=False),
        )
    if not sa.inspect(op.get_bind()).has_table("push_deliveries"):
        op.create_table(
            "push_deliveries",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column(
                "subscription_id",
                sa.Integer,
                sa.ForeignKey("push_subscriptions.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "notification_id",
                sa.Integer,
                sa.ForeignKey("notifications.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("status", sa.String(32), nullable=False),
            sa.Column("attempts", sa.Integer, nullable=False),
            sa.Column("error", sa.Text, nullable=True),
            sa.Column("next_attempt_at", sa.DateTime, nullable=False),
            sa.UniqueConstraint("subscription_id", "notification_id", name="uq_push_delivery"),
        )
        for column in ("subscription_id", "notification_id", "status"):
            op.create_index(f"ix_push_deliveries_{column}", "push_deliveries", [column])


def downgrade() -> None:
    op.drop_table("push_deliveries")
    op.drop_table("push_subscriptions")
