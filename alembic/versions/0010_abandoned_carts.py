"""abandoned carts per product and day"""
import sqlalchemy as sa

from alembic import op

revision = "0010_abandoned_carts"
down_revision = "0009_product_day_totals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("product_day_totals", sa.Column("abandoned_carts", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("product_day_totals", "abandoned_carts")
