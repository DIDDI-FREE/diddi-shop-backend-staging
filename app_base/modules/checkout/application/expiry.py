"""Expire orders whose payment never came (ticket: background work B)."""

import logging
from datetime import UTC, datetime, timedelta

from app_base.modules.checkout.domain.entities import CheckoutStatus
from app_base.modules.orders.domain.entities import FulfillmentStatus

logger = logging.getLogger("diddi_shop.expiry")


class UnpaidOrderExpiryService:
    """Cancel the intent, then the orders, of a checkout left unpaid for too long.

    DiddiPay decides: if it still accepts the cancel, nobody can pay anymore and the stock
    comes back. If the customer is approving, or already paid, nothing is cancelled here.
    """

    def __init__(self, orders, checkout_service, order_service, payments, max_age_minutes: int):
        self.orders = orders
        self.checkout_service = checkout_service
        self.order_service = order_service
        self.payments = payments
        self.max_age = timedelta(minutes=max_age_minutes)

    async def expire_unpaid(self, now: datetime | None = None, limit: int = 100) -> int:
        cutoff = (now or datetime.now(UTC)) - self.max_age
        expired = 0
        seen: set[str] = set()
        for order in await self.orders.list_by_fulfillment_status(FulfillmentStatus.PAYMENT_PENDING, limit):
            if order.checkout_id in seen or datetime.fromisoformat(order.created_at) > cutoff:
                continue
            seen.add(order.checkout_id)
            try:
                if await self._expire_checkout(order):
                    expired += 1
            except Exception:
                logger.exception("Unpaid checkout expiry failed", extra={"checkout_id": order.checkout_id})
        return expired

    async def _abandon(self, order) -> bool:
        """An order whose checkout was never saved: nobody can pay it."""
        for line in order.metadata.get("lines", []):
            # Same key as the checkout rollback: stock already given back is not given twice.
            await self.checkout_service.products.apply_stock(
                line["product_id"], line["quantity"], f"rollback:{order.checkout_id}:product:{line['product_id']}"
            )
        await self.order_service.transition(order.id, FulfillmentStatus.CANCELLED, "checkout.abandoned", "system")
        return True

    async def _expire_checkout(self, order) -> bool:
        if await self.checkout_service.checkouts.get(order.checkout_id) is None:
            return await self._abandon(order)
        checkout = await self.checkout_service.get(order.checkout_id)
        if checkout.status == CheckoutStatus.PAYMENT_SUCCEEDED:
            return False
        if checkout.status == CheckoutStatus.PAYMENT_FAILED or not checkout.payment_intent_id:
            outcome = "failed"
        else:
            outcome = await self.payments.cancel_unpaid(
                checkout.payment_intent_id, f"shop:expire-payment:{checkout.id}:{checkout.payment_attempt}"
            )
        if outcome == "paid":
            # The success callback was missed: apply it instead of cancelling a paid order.
            for order_id in checkout.order_ids:
                await self.order_service.apply_payment_event(order_id, "payment.succeeded", {})
            await self.checkout_service.apply_payment_event(checkout.id, "payment.succeeded", {})
            return False
        if outcome == "busy":
            return False
        for order_id in checkout.order_ids:
            await self.order_service.apply_payment_event(order_id, "payment.cancelled", {})
        await self.checkout_service.apply_payment_event(checkout.id, "payment.cancelled", {})
        return True
