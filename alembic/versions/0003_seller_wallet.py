"""seller wallet: one wallet per shop and its immutable ledger"""
import sqlalchemy as sa

from alembic import op

revision = "0003_seller_wallet"
down_revision = "0002_business_aggregates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "seller_wallets",
        sa.Column("id", sa.String(128), primary_key=True),
        sa.Column("shop_id", sa.String(128), nullable=False, unique=True),
        sa.Column("owner_id", sa.String(128), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="XOF"),
        sa.Column("pending_balance", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("available_balance", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("reserved_balance", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("beneficiary", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_seller_wallets_owner_id", "seller_wallets", ["owner_id"])
    op.create_table(
        "seller_wallet_entries",
        sa.Column("seq", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("id", sa.String(128), nullable=False, unique=True),
        sa.Column("wallet_id", sa.String(128), nullable=False),
        sa.Column("shop_id", sa.String(128), nullable=False),
        sa.Column("entry_type", sa.String(40), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("pending_delta", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("available_delta", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("reserved_delta", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("order_id", sa.String(128)),
        sa.Column("withdrawal_id", sa.String(128)),
        sa.Column("idempotency_key", sa.String(255), nullable=False, unique=True),
        sa.Column("metadata", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_seller_wallet_entries_shop_id", "seller_wallet_entries", ["shop_id"])
    op.create_index("ix_seller_wallet_entries_order_id", "seller_wallet_entries", ["order_id"])


def downgrade() -> None:
    op.drop_index("ix_seller_wallet_entries_order_id", table_name="seller_wallet_entries")
    op.drop_index("ix_seller_wallet_entries_shop_id", table_name="seller_wallet_entries")
    op.drop_table("seller_wallet_entries")
    op.drop_index("ix_seller_wallets_owner_id", table_name="seller_wallets")
    op.drop_table("seller_wallets")
