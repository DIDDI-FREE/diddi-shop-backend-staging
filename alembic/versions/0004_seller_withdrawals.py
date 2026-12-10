"""seller withdrawals and their quotes"""
import sqlalchemy as sa

from alembic import op

revision = "0004_seller_withdrawals"
down_revision = "0003_seller_wallet"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "seller_withdrawals",
        sa.Column("id", sa.String(128), primary_key=True),
        sa.Column("shop_id", sa.String(128), nullable=False),
        sa.Column("owner_id", sa.String(128), nullable=False),
        sa.Column("requested_amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("provider_fee_minor", sa.BigInteger(), nullable=False),
        sa.Column("payout_amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="XOF"),
        sa.Column("beneficiary", sa.Text(), nullable=False),
        sa.Column("requested_by", sa.String(128), nullable=False),
        sa.Column("idempotency_key", sa.String(255), nullable=False, unique=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("remote_payout_id", sa.String(128), unique=True),
        sa.Column("failure_reason", sa.Text()),
        sa.Column("reconciliation_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_reconciliation_at", sa.DateTime(timezone=True)),
        sa.Column("last_reconciled_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_seller_withdrawals_shop_id", "seller_withdrawals", ["shop_id"])
    op.create_index("ix_seller_withdrawals_status", "seller_withdrawals", ["status"])
    op.create_table(
        "seller_withdrawal_quotes",
        sa.Column("id", sa.String(128), primary_key=True),
        sa.Column("shop_id", sa.String(128), nullable=False),
        sa.Column("requested_amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("provider_fee_minor", sa.BigInteger(), nullable=False),
        sa.Column("payout_amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="XOF"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_seller_withdrawal_quotes_shop_id", "seller_withdrawal_quotes", ["shop_id"])


def downgrade() -> None:
    op.drop_index("ix_seller_withdrawal_quotes_shop_id", table_name="seller_withdrawal_quotes")
    op.drop_table("seller_withdrawal_quotes")
    op.drop_index("ix_seller_withdrawals_status", table_name="seller_withdrawals")
    op.drop_index("ix_seller_withdrawals_shop_id", table_name="seller_withdrawals")
    op.drop_table("seller_withdrawals")
