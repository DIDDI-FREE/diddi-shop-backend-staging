"""Keep the raw events for a limited time; keep what they add up to, per product and per day."""

import logging
from datetime import UTC, datetime, timedelta

from app_base.modules.analytics.domain.entities import UsageEventRepository

logger = logging.getLogger("diddi_shop.analytics")

# An app that was offline may send events up to 7 days old (collector.MAX_AGE): a day is final 8 days later.
RECOUNT_DAYS = 9


class UsageRetentionService:
    def __init__(
        self, repository: UsageEventRepository, retention_days: int, abandon_after_hours: int = 24
    ) -> None:
        self.repository = repository
        self.abandon_after = timedelta(hours=abandon_after_hours)
        self.retention = timedelta(days=retention_days)

    async def run_once(self, now: datetime | None = None) -> int:
        """Count the recent days again, then delete the raw events that are too old. Safe to run at any moment and
        as often as wanted. Returns how many raw events were deleted."""
        now = now or datetime.now(UTC)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        for back in range(RECOUNT_DAYS):
            start = midnight - timedelta(days=back)
            totals = await self.repository.day_totals(start, start + timedelta(days=1), now, self.abandon_after)
            await self.repository.replace_day_totals(start.date(), totals)
        return await self.repository.purge_received_before(now - self.retention)
