import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app_base.core.errors import (
    ClaimAlreadyOpenError,
    ClaimWindowExpiredError,
    ConflictError,
    DeliveryAlreadyPickedUpError,
    OrderNotCancellableError,
)
from app_base.modules.claims.domain.entities import Claim, ClaimDecision, ClaimStatus
from app_base.modules.delivery.domain.entities import DeliveryStatus

SUPPORTED_REFUND_METHODS = {"wave", "mtn_momo", "orange_money"}
logger = logging.getLogger("diddi_shop.finance")
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.domain.financial import seller_net_minor
from app_base.modules.rewards.application.use_cases import RewardsService
from app_base.shared_kernel.money import ceil_xof, floor_available_xof


class FinancialPort:
    async def refund(self, payment_intent_id: str, amount_minor: int, idempotency_key: str) -> dict | None:
        raise NotImplementedError

    async def release(self, order_id: str, amount_minor: int, idempotency_key: str) -> None:
        raise NotImplementedError

    async def get_payment_intent(self, payment_intent_id: str) -> dict:
        raise NotImplementedError


class FinanceService:
    def __init__(
        self,
        orders,
        claims,
        financial: FinancialPort,
        products=None,
        delivery=None,
        seller_release_enabled: bool = False,
        rewards: RewardsService | None = None,
        claim_window_hours: int = 72,
        wallet=None,
        deliveries=None,
    ):
        self.deliveries = deliveries  # our own record of the delivery, told when we cancel it
        self.orders = orders
        self.claims = claims
        self.financial = financial
        self.products = products
        self.delivery = delivery
        self.seller_release_enabled = seller_release_enabled
        self.rewards = rewards
        self.claim_window_hours = claim_window_hours
        self.wallet = wallet

    async def cancel_after_delivery_closed(self, order_id: str, reason: str) -> Order:
        """Cancel an order whose DiddiSend delivery ended without a courier. DiddiSend is the author, not the buyer."""
        return await self.cancel(order_id, reason, actor="diddisend", cancel_delivery=False)

    def _record_refund(self, order: Order, refund: dict | None, amount: int, claim_id: str | None = None) -> None:
        """Remember what was asked, so a later read of the intent can tell when it is done."""
        order.metadata["refund_expected_minor"] = amount
        if refund and refund.get("refund_id"):
            order.metadata["refund_id"] = refund["refund_id"]
        if claim_id:
            order.metadata["refund_claim_id"] = claim_id

    async def _settle_refund(self, order_id: str, amount: int, refund_id: str | None) -> Order:
        """The money is back: same transition as a `payment.refunded` callback (idempotent)."""
        order = await self.orders.get(order_id)
        settled = await self.orders.apply_payment_event(order_id, "payment.refunded", {
            "amount_minor": amount,
            "refund_id": refund_id,
            "partial": amount < order.total_minor,
        })
        claim_id = settled.metadata.get("refund_claim_id")
        claim = await self.claims.get(claim_id) if claim_id else None
        if claim is not None and claim.refund_status != "succeeded":
            claim.refund_status = "succeeded"
            claim.refunded_at = datetime.now(UTC)
            await self.claims.save(claim)
        return settled

    async def _settle_if_succeeded(self, order: Order, refund: dict | None, amount: int) -> Order:
        if str((refund or {}).get("status", "")).lower() == "succeeded":
            return await self._settle_refund(order.id, amount, (refund or {}).get("refund_id"))
        return order

    async def handle_refund_event(self, order_ids: list[str], event_type: str, data: dict) -> int:
        """DiddiPay's refund result for one of these orders (ticket 279). Returns orders settled.

        `diddipay.refund.succeeded.v1` is the same transition as a `payment.refunded` callback;
        `...failed.v1` leaves the order in REFUND_PENDING and marks it for support (money is NOT back);
        `...unknown.v1` is not a result (a final succeeded or failed follows) and is ignored.
        The refund is matched by its id, or, before the id was stored, by the amount asked on an order
        still waiting; if it is still ambiguous nothing is guessed: the read-back loop (253) settles it.
        """
        outcome = event_type.removeprefix("diddipay.refund.").removesuffix(".v1")
        if outcome not in {"succeeded", "failed"}:
            return 0
        refund_id = str(data.get("refund_id") or "")
        amount = ceil_xof(data.get("amount") or 0)
        orders = [await self.orders.get(order_id) for order_id in order_ids]
        matches = [o for o in orders if refund_id and o.metadata.get("refund_id") == refund_id]
        if not matches:
            matches = [
                o for o in orders
                if o.payment_status == PaymentStatus.REFUND_PENDING and not o.metadata.get("refund_id")
                and o.metadata.get("refund_expected_minor") == amount
            ]
        if len(matches) != 1:
            logger.warning("refund.event_unmatched", extra={"refund_id": refund_id, "candidates": len(matches)})
            return 0
        order = matches[0]
        if outcome == "failed":
            order.metadata["refund_failed"] = {"refund_id": refund_id, "provider_status": data.get("provider_status")}
            await self.orders.repository.save(order)
            logger.error("refund.failed", extra={"order_id": order.id, "refund_id": refund_id})
            return 0
        if order.payment_status in {PaymentStatus.REFUNDED, PaymentStatus.PARTIALLY_REFUNDED} and (
            order.metadata.get("refund_id") == refund_id
        ):
            return 0  # this refund was already settled (by the loop, or by a replayed event)
        await self._settle_refund(order.id, amount, refund_id)
        return 1

    async def reconcile_pending_refunds(self, limit: int = 100) -> int:
        """Finish orders left in REFUND_PENDING (ticket 253).

        DiddiPay sends no refund-result callback to modules, so Shop reads the intent back:
        once `refunded_amount` covers what was asked, the order becomes REFUNDED. An order
        whose refund request never went out (a failure after the cancel) is requested again.
        """
        settled = 0
        for order in await self.orders.repository.list_by_payment_status(PaymentStatus.REFUND_PENDING, limit):
            try:
                if await self._reconcile_one(order):
                    settled += 1
            except Exception:
                logger.exception("Refund reconciliation failed", extra={"order_id": order.id})
        return settled

    async def _payment_state(self, order: Order) -> str:
        """`not_paid` (closed without money), `open` (may still be paid) or `unknown` (ask for the refund)."""
        try:
            intent = await self.financial.get_payment_intent(order.metadata["payment_intent_id"])
        except Exception:
            logger.exception("Payment state unreadable", extra={"order_id": order.id})
            return "open"
        status = str((intent or {}).get("status", "")).lower()
        if status in {"failed", "cancelled"}:
            return "not_paid"
        if status in {"processing", "requires_action", "requires_payment_method", "pending", "created"}:
            return "open"
        return "unknown"

    async def _reconcile_one(self, order: Order) -> bool:
        payment_id = order.metadata.get("payment_intent_id", order.checkout_id)
        expected = order.metadata.get("refund_expected_minor", order.total_minor)
        if not order.metadata.get("refund_operation"):
            state = await self._payment_state(order) if order.metadata.get("payment_intent_id") else "unknown"
            if state == "open":
                return False
            if state == "not_paid":
                order.payment_status = PaymentStatus.PENDING
                await self.orders.repository.save(order)
                return True
            operation = f"shop:refund:{order.id}:1"
            refund = await self.financial.refund(payment_id, order.total_minor, operation)
            order.metadata["refund_operation"] = operation
            self._record_refund(order, refund, order.total_minor)
            await self.orders.repository.save(order)
            order = await self._settle_if_succeeded(order, refund, order.total_minor)
            return order.payment_status != PaymentStatus.REFUND_PENDING
        intent = await self.financial.get_payment_intent(payment_id)
        if ceil_xof(intent.get("refunded_amount") or 0) < expected:
            return False
        await self._settle_refund(order.id, expected, order.metadata.get("refund_id"))
        return True

    async def cancel(
        self, order_id: str, reason: str, *, actor: str = "buyer", cancel_delivery: bool = True
    ) -> Order:
        order = await self.orders.get(order_id)
        if order.fulfillment_status == FulfillmentStatus.CANCELLED:
            return order
        if order.fulfillment_status in {FulfillmentStatus.PICKED_UP, FulfillmentStatus.IN_TRANSIT, FulfillmentStatus.DELIVERED}:
            if order.fulfillment_status == FulfillmentStatus.PICKED_UP:
                raise DeliveryAlreadyPickedUpError("delivery has already been picked up")
            raise OrderNotCancellableError("order cannot be cancelled after pickup")
        if order.payment_status == PaymentStatus.PENDING and self.rewards and order.metadata.get("rewards"):
            reward = self.rewards.from_metadata(order.metadata["rewards"])
            if not reward.consumption_id:
                await self.rewards.release(reward)
        unpaid = (order.fulfillment_status == FulfillmentStatus.PAYMENT_PENDING
                  and order.payment_status == PaymentStatus.PENDING)
        order.transition(FulfillmentStatus.CANCELLED, reason=reason, actor=actor)
        order.payment_status = PaymentStatus.REFUND_PENDING
        if self.products:
            for line in order.stock_lines():
                await self.products.apply_stock(line["product_id"], line["quantity"], f"cancel:{order.id}:product:{line['product_id']}")
        if cancel_delivery and self.delivery and order.delivery_id:
            await self.delivery.cancel_delivery(order.delivery_id, f"shop:cancel-delivery:{order.id}:1")
            await self._mark_delivery_cancelled(order.id)
        await self.orders.repository.save(order)
        if unpaid:
            state = await self._payment_state(order) if order.metadata.get("payment_intent_id") else "not_paid"
            if state == "not_paid":
                order.payment_status = PaymentStatus.PENDING  # nothing was received: nothing to refund
                await self.orders.repository.save(order)
            if state in {"not_paid", "open"}:
                return order  # an open payment is refunded by the sweep if it ever succeeds
        payment_id = order.metadata.get("payment_intent_id", order.checkout_id)
        if order.metadata.get("refund_operation") != f"shop:refund:{order.id}:1":
            operation = f"shop:refund:{order.id}:1"
            refund = await self.financial.refund(payment_id, order.total_minor, operation)
            order.metadata["refund_operation"] = operation
            self._record_refund(order, refund, order.total_minor)
            await self.orders.repository.save(order)
            return await self._settle_if_succeeded(order, refund, order.total_minor)
        return order

    async def _mark_delivery_cancelled(self, order_id: str) -> None:
        """DiddiSend sends no event for a cancel we asked for: the buyer must not keep seeing a courier on the way."""
        if self.deliveries is None:
            return
        projection = await self.deliveries.get_by_order(order_id)
        if projection is not None and projection.status not in {DeliveryStatus.CANCELLED, DeliveryStatus.DELIVERED}:
            projection.status = DeliveryStatus.CANCELLED
            projection.dropoff_code = None
            await self.deliveries.save(projection)

    async def expire_seller_confirmation(self, order_id: str) -> Order:
        return await self.cancel(order_id, "seller_unresponsive", actor="system")

    async def expire_overdue_seller_confirmations(self, now: datetime | None = None, limit: int = 100) -> int:
        """Cancel and refund paid orders the seller did not confirm before their deadline."""
        now = now or datetime.now(UTC)
        expired = 0
        for order in await self.orders.repository.list_by_fulfillment_status(FulfillmentStatus.TO_CONFIRM, limit):
            try:
                deadline = datetime.fromisoformat(order.seller_confirmation_deadline or "")
            except ValueError:
                continue
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=UTC)
            if now < deadline:
                continue
            try:
                await self.expire_seller_confirmation(order.id)
                expired += 1
            except Exception:
                logger.exception("Seller confirmation expiry failed", extra={"order_id": order.id})
        return expired

    async def open_claim(
        self,
        order_id: str,
        customer_id: str,
        reason: str,
        now: datetime | None = None,
        *,
        reason_code: str = "other",
        evidence_file_ids: list[str] | None = None,
    ) -> Claim:
        order = await self.orders.get(order_id)
        now = now or datetime.now(UTC)
        if await self.claims.get_open_for_order(order_id):  # before the status: the claim made it DISPUTED
            raise ClaimAlreadyOpenError("claim already open")
        if order.fulfillment_status != FulfillmentStatus.DELIVERED:
            raise ConflictError("claim requires delivered order")
        delivered_at = order.metadata.get("delivered_at")
        if isinstance(delivered_at, str):
            delivered_at = datetime.fromisoformat(delivered_at)
        claim_deadline = delivered_at + timedelta(hours=self.claim_window_hours) if delivered_at else None
        if claim_deadline and now > claim_deadline:
            raise ClaimWindowExpiredError("claim window expired")
        claim = Claim(
            str(uuid4()), order_id, customer_id, reason, now,
            reason_code=reason_code,
            evidence_file_ids=list(evidence_file_ids or []),
            delivered_at=delivered_at,
            claim_deadline=claim_deadline,
        )
        order.transition(FulfillmentStatus.DISPUTED, reason="claim.opened", actor=customer_id)
        if self.seller_release_enabled:
            order.payment_status = PaymentStatus.RELEASE_BLOCKED
        await self.claims.save(claim)
        await self.orders.repository.save(order)
        return claim

    async def decide(self, claim_id: str, decision: ClaimDecision, amount_to_refund: int = 0) -> Claim:
        amount_to_refund = ceil_xof(amount_to_refund)
        settle: tuple[int, dict | None] | None = None
        claim = await self.claims.get(claim_id)
        if claim is None or claim.status != ClaimStatus.OPEN:
            raise ConflictError("claim is not open")
        order = await self.orders.get(claim.order_id)
        if decision in {ClaimDecision.BUYER, ClaimDecision.PARTIAL} and amount_to_refund > order.total_minor:
            raise ConflictError("refund exceeds order total")
        claim.status = ClaimStatus.DECIDED
        claim.decision = decision
        claim.amount_to_refund = amount_to_refund
        claim.decided_at = datetime.now(UTC)
        if decision in {ClaimDecision.BUYER, ClaimDecision.PARTIAL}:
            amount = amount_to_refund or order.total_minor
            order.payment_status = PaymentStatus.REFUND_PENDING
            payment_id = order.metadata.get("payment_intent_id", order.checkout_id)
            operation = f"shop:refund:{order.id}:claim:{claim.id}"
            if order.metadata.get("refund_operation") != operation:
                refund = await self.financial.refund(payment_id, amount, operation)
                order.metadata["refund_operation"] = operation
                claim.refund_status = str((refund or {}).get("status", "pending")).lower()
                raw_refund_method = (
                    (refund or {}).get("payment_method")
                    or order.metadata.get("payment_method")
                    or order.metadata.get("delivery_request", {}).get("payment_method")
                )
                claim.refund_method = (
                    str(raw_refund_method).lower()
                    if str(raw_refund_method).lower() in SUPPORTED_REFUND_METHODS
                    else None
                )
                refund_reference = (refund or {}).get("refund_id")
                claim.refund_reference_masked = f"****{str(refund_reference)[-4:]}" if refund_reference else None
                claim.refunded_at = datetime.now(UTC) if claim.refund_status == "succeeded" else None
                self._record_refund(order, refund, amount, claim.id)
                if self.wallet is not None:
                    # Taken back now, not when the refund settles: the seller must not withdraw it meanwhile.
                    await self.wallet.reverse_for_refund(order, amount, operation)
                settle = (amount, refund)
        else:
            if self.seller_release_enabled:
                order.payment_status = PaymentStatus.RELEASE_PENDING
                operation = f"shop:release:{order.id}:1"
                if order.metadata.get("release_operation") != operation:
                    await self.financial.release(
                        order.id,
                        floor_available_xof(seller_net_minor(order)),
                        operation,
                    )
                    order.metadata["release_operation"] = operation
        order.transition(FulfillmentStatus.CLOSED, reason=f"claim.decided:{decision.value}", actor="support")
        await self.claims.save(claim)
        await self.orders.repository.save(order)
        if settle is not None:
            await self._settle_if_succeeded(order, settle[1], settle[0])
        return await self.claims.get(claim.id)

    async def release_if_eligible(self, order_id: str, now: datetime | None = None) -> Order:
        order = await self.orders.get(order_id)
        if not self.seller_release_enabled:
            return order
        if order.fulfillment_status != FulfillmentStatus.DELIVERED:
            raise ConflictError("release requires delivered order")
        if await self.claims.get_open_for_order(order_id):
            order.payment_status = PaymentStatus.RELEASE_BLOCKED
            await self.orders.repository.save(order)
            return order
        eligible_at = order.metadata.get("release_eligible_at")
        now = now or datetime.now(UTC)
        if eligible_at and now < eligible_at:
            raise ConflictError("release delay has not elapsed")
        order.payment_status = PaymentStatus.RELEASE_PENDING
        operation = f"shop:release:{order.id}:1"
        if order.metadata.get("release_operation") != operation:
            await self.financial.release(
                order.id,
                floor_available_xof(seller_net_minor(order)),
                operation,
            )
            order.metadata["release_operation"] = operation
        await self.orders.repository.save(order)
        return order

    async def handle_delivery_failure(self, order_id: str, event_type: str) -> Order:
        order = await self.orders.get(order_id)
        if order.payment_status in {PaymentStatus.REFUNDED, PaymentStatus.PARTIALLY_REFUNDED}:
            return order
        operation = f"shop:refund:{order.id}:delivery"
        order.payment_status = PaymentStatus.REFUND_PENDING
        payment_id = order.metadata.get("payment_intent_id", order.checkout_id)
        refund = None
        if order.metadata.get("refund_operation") != operation:
            refund = await self.financial.refund(payment_id, order.total_minor, operation)
            order.metadata["refund_operation"] = operation
            self._record_refund(order, refund, order.total_minor)
        await self.orders.repository.save(order)
        return await self._settle_if_succeeded(order, refund, order.total_minor)
