import logging
from datetime import UTC, datetime, timedelta

from app_base.modules.analytics.domain.entities import (
    EVENT_TYPES,
    PLATFORMS,
    UsageEvent,
    UsageEventRepository,
)

logger = logging.getLogger("diddi_shop.analytics")

MAX_AGE = timedelta(days=7)  # an app that was offline sends its backlog, but not forever
MAX_FUTURE = timedelta(minutes=5)  # clocks drift a little


class EventCollector:
    def __init__(self, repository: UsageEventRepository) -> None:
        self.repository = repository

    async def collect(
        self, batch: dict, events: list[dict], *, user_id: str | None, now: datetime | None = None
    ) -> tuple[int, int]:
        """Store what is valid and new. Returns (accepted, ignored): an unknown type, a date that is too old or in
        the future, an unknown platform or an event already received is ignored, never an error."""
        now = now or datetime.now(UTC)
        context = batch.get("context") or {}
        platform = context.get("platform")
        valid: list[UsageEvent] = []
        if platform in PLATFORMS:
            for raw in events:
                occurred_at = raw["occurred_at"]
                if occurred_at.tzinfo is None:
                    occurred_at = occurred_at.replace(tzinfo=UTC)
                if raw["type"] not in EVENT_TYPES or not now - MAX_AGE <= occurred_at <= now + MAX_FUTURE:
                    continue
                valid.append(UsageEvent(
                    event_id=raw["event_id"], type=raw["type"], occurred_at=occurred_at, received_at=now,
                    anonymous_id=batch["anonymous_id"], user_id=user_id, session_id=batch.get("session_id"),
                    platform=platform, product_id=raw.get("product_id"), shop_id=raw.get("shop_id"),
                    quantity=raw.get("quantity"), screen=raw.get("screen"),
                    app_version=context.get("app_version"), os_version=context.get("os_version"),
                    device_model=context.get("device_model"), browser=context.get("browser"),
                    locale=context.get("locale"),
                ))
        accepted = await self.repository.add_many(valid) if valid else 0
        if user_id is not None and platform in PLATFORMS:
            await self.repository.link_anonymous(batch["anonymous_id"], user_id)
        return accepted, len(events) - accepted
