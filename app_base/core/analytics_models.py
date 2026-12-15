from datetime import date, datetime

from sqlalchemy import Date, DateTime, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app_base.core.platform_models import Base


class UsageEventRecord(Base):
    __tablename__ = "usage_events"
    __table_args__ = (
        Index("ix_usage_events_received_at", "received_at"),  # the purge by age (step E2)
        Index("ix_usage_events_type_product", "type", "product_id", "occurred_at"),  # the daily totals (step E2)
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    anonymous_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String(128), index=True)
    session_id: Mapped[str | None] = mapped_column(String(64))
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    product_id: Mapped[str | None] = mapped_column(String(128))
    shop_id: Mapped[str | None] = mapped_column(String(128))
    quantity: Mapped[int | None] = mapped_column(Integer)
    screen: Mapped[str | None] = mapped_column(String(40))
    app_version: Mapped[str | None] = mapped_column(String(32))
    os_version: Mapped[str | None] = mapped_column(String(32))
    device_model: Mapped[str | None] = mapped_column(String(64))
    browser: Mapped[str | None] = mapped_column(String(64))
    locale: Mapped[str | None] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(8), nullable=False, default="client")


class ProductDayTotalsRecord(Base):
    """What the raw events add up to, per product and per day (UTC). Kept when the events are purged."""

    __tablename__ = "product_day_totals"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    product_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    shop_id: Mapped[str | None] = mapped_column(String(128), index=True)
    impressions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    clicks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    views: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cart_adds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    checkout_starts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    orders_placed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    units_ordered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    abandoned_carts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
