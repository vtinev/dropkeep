"""Remember the link a source pack was added from."""

import sqlalchemy as sa
from alembic import op

revision = "0009_pack_origin"
down_revision = "0008_drop_match_candidates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("source_packs")}
    if "origin" not in columns:
        with op.batch_alter_table("source_packs") as batch:
            batch.add_column(sa.Column("origin", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("source_packs") as batch:
        batch.drop_column("origin")
