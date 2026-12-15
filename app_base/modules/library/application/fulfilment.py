"""What a paid digital order triggers: delivery date, the seller's credit, and the buyer's access."""

import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app_base.modules.library.domain.entities import Entitlement, EntitlementRepository
from app_base.modules.orders.domain.entities import Order
from app_base.modules.orders.domain.interfaces import OrderRepository

logger = logging.getLogger("diddi_shop.library")


class DigitalFulfilment:
    """Every step is idempotent, so the sweep can run them again for an order a crash interrupted."""

    def __init__(
        self,
        orders: OrderRepository,
        entitlements: EntitlementRepository,
        wallet=None,
        *,
        seller_release_enabled: bool = False,
    ) -> None:
        self.orders = orders
        self.entitlements = entitlements
        self.wallet = wallet
        self.seller_release_enabled = seller_release_enabled

    async def on_digital_delivered(self, order: Order) -> None:
        now = datetime.now(UTC)
        order.metadata.setdefault("delivered_at", now)
        if self.seller_release_enabled:
            order.metadata.setdefault("release_eligible_at", now + timedelta(hours=72))
        await self.orders.save(order)
        if self.wallet is not None:
            await self.wallet.credit_delivered_order(order)
        await self.grant(order)

    async def on_digital_refunded(self, order: Order) -> None:
        """A full refund ends the access. A partial one does not: the buyer keeps what was not refunded."""
        revoked = await self.entitlements.revoke_for_order(order.id)
        if revoked:
            logger.info("Digital access revoked", extra={"order_id": order.id, "count": revoked})

    async def grant(self, order: Order) -> int:
        granted = 0
        for product_id, document in (order.metadata.get("digital_documents") or {}).items():
            added = await self.entitlements.add(Entitlement(
                id=str(uuid4()),
                order_id=order.id,
                product_id=product_id,
                shop_id=order.shop_id,
                buyer_id=str((order.metadata.get("delivery_request") or {}).get("customer_user_id")),
                document_file_id=document["file_id"],
                document_pages=document["pages"],
                document_sha256=document["sha256"],
            ))
            granted += int(added)
        return granted

    async def repair(self, limit: int = 100) -> int:
        """Finish the orders delivered without access, and credit them (both are idempotent)."""
        repaired = 0
        for order_id in await self.entitlements.order_ids_awaiting_access(limit):
            order = await self.orders.get(order_id)
            if order is None:
                continue
            try:
                await self.on_digital_delivered(order)
                repaired += 1
            except Exception:
                logger.exception("Digital access repair failed", extra={"order_id": order_id})
        return repaired
