"""digital products: the kind of an order, and what each buyer may read"""
import sqlalchemy as sa

from alembic import op

revision = "0007_digital_entitlements"
down_revision = "0006_requeue_rewards_facts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("kind", sa.String(16), nullable=False, server_default="physical"))
    op.create_index("ix_orders_kind", "orders", ["kind"])
    op.create_table(
        "digital_entitlements",
        sa.Column("id", sa.String(128), primary_key=True),
        sa.Column("order_id", sa.String(128), nullable=False),
        sa.Column("product_id", sa.String(128), nullable=False),
        sa.Column("shop_id", sa.String(128), nullable=False),
        sa.Column("buyer_id", sa.String(128), nullable=False),
        sa.Column("document_file_id", sa.String(128), nullable=False),
        sa.Column("document_pages", sa.Integer(), nullable=False),
        sa.Column("document_sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("first_read_at", sa.DateTime(timezone=True)),
        sa.Column("pages_read", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("order_id", "product_id", name="uq_entitlement_order_product"),
    )
    op.create_index("ix_digital_entitlements_buyer_id", "digital_entitlements", ["buyer_id"])


def downgrade() -> None:
    op.drop_index("ix_digital_entitlements_buyer_id", table_name="digital_entitlements")
    op.drop_table("digital_entitlements")
    op.drop_index("ix_orders_kind", table_name="orders")
    op.drop_column("orders", "kind")
