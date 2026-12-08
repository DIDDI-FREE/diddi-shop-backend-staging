"""facts waiting to be reported to DiddiRewards"""
import sqlalchemy as sa

from alembic import op

revision = "0003_rewards_fact_outbox"
down_revision = "0002_business_aggregates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rewards_fact_outbox",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("fact_id", sa.String(160), nullable=False, unique=True),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.Text()),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_rewards_fact_outbox_due", "rewards_fact_outbox", ["status", "available_at"])


def downgrade() -> None:
    op.drop_index("ix_rewards_fact_outbox_due", table_name="rewards_fact_outbox")
    op.drop_table("rewards_fact_outbox")
