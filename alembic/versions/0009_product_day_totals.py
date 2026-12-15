"""daily totals per product, kept after the raw usage events are purged"""
import sqlalchemy as sa

from alembic import op

revision = "0009_product_day_totals"
down_revision = "0008_usage_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "product_day_totals",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("product_id", sa.String(128), primary_key=True),
        sa.Column("shop_id", sa.String(128)),
        *(sa.Column(name, sa.Integer(), nullable=False, server_default="0") for name in (
            "impressions", "clicks", "views", "cart_adds", "checkout_starts", "orders_placed", "units_ordered")),
    )
    op.create_index("ix_product_day_totals_shop_id", "product_day_totals", ["shop_id"])


def downgrade() -> None:
    op.drop_index("ix_product_day_totals_shop_id", table_name="product_day_totals")
    op.drop_table("product_day_totals")
