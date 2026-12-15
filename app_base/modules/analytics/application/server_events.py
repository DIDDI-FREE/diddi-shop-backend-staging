"""Events only the server can know: an order was created."""

import hashlib
import logging
from datetime import UTC, datetime

from app_base.modules.analytics.domain.entities import ORDER_PLACED, UsageEvent, UsageEventRepository

logger = logging.getLogger("diddi_shop.analytics")


def _event_id(order_id: str, product_id: str) -> str:
    """Always the same for the same line, and short enough for the column."""
    return f"o-{order_id}-{hashlib.sha1(product_id.encode()).hexdigest()[:12]}"[:64]


class OrderEventRecorder:
    def __init__(self, repository: UsageEventRepository) -> None:
        self.repository = repository

    async def order_placed(self, user_id: str, shop_id: str, order_id: str, lines: list[dict]) -> None:
        """One event per product of the order. It never makes the checkout fail: counting is not worth a sale."""
        now = datetime.now(UTC)
        try:
            await self.repository.add_many([
                UsageEvent(
                    event_id=_event_id(order_id, line["product_id"]), type=ORDER_PLACED, occurred_at=now,
                    received_at=now, anonymous_id="server", user_id=user_id, session_id=None, platform="server",
                    product_id=line["product_id"], shop_id=shop_id, quantity=line["quantity"], source="server",
                )
                for line in lines
            ])
        except Exception:
            logger.exception("Order event not recorded", extra={"order_id": order_id})
