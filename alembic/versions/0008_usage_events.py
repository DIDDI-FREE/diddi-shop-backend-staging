"""usage events reported by the app (visitors and buyers): clicks, views, cart changes"""
import sqlalchemy as sa

from alembic import op

revision = "0008_usage_events"
down_revision = "0007_digital_entitlements"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "usage_events",
        sa.Column("seq", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("event_id", sa.String(64), nullable=False, unique=True),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("anonymous_id", sa.String(64), nullable=False),
        sa.Column("user_id", sa.String(128)),
        sa.Column("session_id", sa.String(64)),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("product_id", sa.String(128)),
        sa.Column("shop_id", sa.String(128)),
        sa.Column("quantity", sa.Integer()),
        sa.Column("screen", sa.String(40)),
        sa.Column("app_version", sa.String(32)),
        sa.Column("os_version", sa.String(32)),
        sa.Column("device_model", sa.String(64)),
        sa.Column("browser", sa.String(64)),
        sa.Column("locale", sa.String(16)),
        sa.Column("source", sa.String(8), nullable=False, server_default="client"),
    )
    op.create_index("ix_usage_events_anonymous_id", "usage_events", ["anonymous_id"])
    op.create_index("ix_usage_events_user_id", "usage_events", ["user_id"])
    op.create_index("ix_usage_events_received_at", "usage_events", ["received_at"])
    op.create_index("ix_usage_events_type_product", "usage_events", ["type", "product_id", "occurred_at"])


def downgrade() -> None:
    op.drop_table("usage_events")
