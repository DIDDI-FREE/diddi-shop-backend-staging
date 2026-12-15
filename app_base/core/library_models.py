from datetime import datetime

from sqlalchemy import DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app_base.core.platform_models import Base


class EntitlementRecord(Base):
    __tablename__ = "digital_entitlements"
    __table_args__ = (UniqueConstraint("order_id", "product_id", name="uq_entitlement_order_product"),)
    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    order_id: Mapped[str] = mapped_column(String(128), nullable=False)
    product_id: Mapped[str] = mapped_column(String(128), nullable=False)
    shop_id: Mapped[str] = mapped_column(String(128), nullable=False)
    buyer_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    document_file_id: Mapped[str] = mapped_column(String(128), nullable=False)
    document_pages: Mapped[int] = mapped_column(Integer, nullable=False)
    document_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pages_read: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
