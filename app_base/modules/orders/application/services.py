from app_base.core.errors import NotFoundError
from typing import Protocol

from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, OrderKind, PaymentStatus
from app_base.modules.orders.domain.financial import snapshot_of
from app_base.modules.orders.domain.interfaces import OrderRepository
from app_base.modules.rewards.application.facts import RewardFactReporter
from app_base.modules.rewards.application.use_cases import RewardsService
from app_base.shared_kernel.events.outbox import OutboxMessage, append_outbox, new_outbox_message
from app_base.shared_kernel.money import ceil_xof


def seller_net_minor_or_zero(order: Order) -> int:
    """The seller's share for Rewards: the snapshot, else the old key, else 0 (as before)."""
    snapshot = snapshot_of(order)
    if snapshot is not None:
        return snapshot.seller_net_minor
    return order.metadata.get("professional_payout_minor", 0)


class DigitalDeliveryPort(Protocol):
    async def on_digital_delivered(self, order: Order) -> None: ...

    async def on_digital_refunded(self, order: Order) -> None: ...


class OrderService:
    def __init__(
        self,
        repository: OrderRepository,
        outbox: list[OutboxMessage],
        rewards: RewardsService | None = None,
        facts: RewardFactReporter | None = None,
        digital_delivery: DigitalDeliveryPort | None = None,
    ):
        self.repository = repository
        self.outbox = outbox
        self.rewards = rewards
        self.facts = facts
        self.digital_delivery = digital_delivery

    async def get(self, order_id: str) -> Order:
        order = await self.repository.get(order_id)
        if order is None:
            raise NotFoundError(f"Order {order_id} not found")
        return order

    async def list_for_shop(self, shop_id: str, *, status: FulfillmentStatus | None = None) -> list[Order]:
        orders = await self.repository.list_for_shop(shop_id)
        if status is not None:
            orders = [order for order in orders if order.fulfillment_status == status]
        return orders

    async def transition(self, order_id: str, target: FulfillmentStatus, reason: str, actor: str) -> Order:
        order = await self.get(order_id)
        return await self._transition(order, target, reason, actor)

    async def _transition(self, order: Order, target: FulfillmentStatus, reason: str, actor: str) -> Order:
        # Persist the mutated aggregate, not a fresh copy that loses payment/rewards.
        unpaid = order.payment_status == PaymentStatus.PENDING
        history = order.transition(target, reason=reason, actor=actor)
        if self.facts is not None and target == FulfillmentStatus.DELIVERED:
            await self.facts.report_paid(order)  # marks the order, saved just below
        await self.repository.save(order)
        if self.facts is not None and target == FulfillmentStatus.CANCELLED and unpaid:
            await self.facts.report_cancelled(order)
        await append_outbox(self.outbox, new_outbox_message(
            event_type=f"order.{target.value.lower()}",
            aggregate_type="order",
            aggregate_id=order.id,
            payload={"order_id": order.id, "shop_id": order.shop_id, "history": history},
        ))
        return order

    async def apply_payment_event(self, order_id: str, event_type: str, payload: dict) -> Order:
        order = await self.get(order_id)
        if event_type == "payment.succeeded" and order.fulfillment_status == FulfillmentStatus.CANCELLED:
            # The payment arrived after the order was cancelled (expiry, failure): DiddiPay holds
            # money for an order that no longer exists. Ask for the refund; the refund sweep sends it.
            if order.payment_status not in {PaymentStatus.REFUNDED, PaymentStatus.REFUND_PENDING}:
                order.payment_status = PaymentStatus.REFUND_PENDING
                await self.repository.save(order)
            return order
        if event_type == "payment.succeeded":
            order.payment_status = PaymentStatus.HELD
            if order.fulfillment_status == FulfillmentStatus.PAYMENT_PENDING:
                await self._confirm_reward(order, payload)
                if order.kind == OrderKind.DIGITAL:
                    delivered = await self._transition(order, FulfillmentStatus.DELIVERED, "payment.succeeded", "diddipay")
                    if self.digital_delivery is not None:
                        await self.digital_delivery.on_digital_delivered(delivered)
                    return delivered
                return await self._transition(order, FulfillmentStatus.TO_CONFIRM, "payment.succeeded", "diddipay")
            await self.repository.save(order)
            return order
        if event_type in {"payment.failed", "payment.cancelled"}:
            order.payment_status = PaymentStatus.PENDING
            await self._release_reward(order)
            if order.fulfillment_status == FulfillmentStatus.PAYMENT_PENDING:
                return await self._transition(order, FulfillmentStatus.CANCELLED, event_type, "diddipay")
        if event_type == "payment.refunded":
            order.payment_status = PaymentStatus.PARTIALLY_REFUNDED if payload.get("partial") else PaymentStatus.REFUNDED
            if order.kind == OrderKind.DIGITAL and not payload.get("partial") and self.digital_delivery is not None:
                await self.digital_delivery.on_digital_refunded(order)
            await self._correct_reward(order, payload)
            if self.facts is not None:
                await self.facts.report_refunded(
                    order,
                    payload.get("amount_minor", order.total_minor),
                    full=not payload.get("partial"),
                    refund_id=payload.get("refund_id"),
                )
        if event_type == "seller.release.completed":
            order.payment_status = PaymentStatus.RELEASED
        await self.repository.save(order)
        return order

    async def _release_reward(self, order: Order) -> None:
        if self.rewards is None or not order.metadata.get("rewards"):
            return
        reward = self.rewards.from_metadata(order.metadata["rewards"])
        if reward.consumption_id:
            return
        await self.rewards.release(reward)

    async def _confirm_reward(self, order: Order, payload: dict) -> None:
        if self.rewards is None or not order.metadata.get("rewards"):
            return
        reward = self.rewards.from_metadata(order.metadata["rewards"])
        if reward.consumption_id:
            return
        result = await self.rewards.consume(
            reward,
            order.id,
            client_paid_minor=ceil_xof(payload.get("amount_minor", order.total_minor)),
            professional_payout_minor=ceil_xof(seller_net_minor_or_zero(order)),
            diddi_contribution_minor=reward.discount_minor,
            payment_reference=payload.get("payment_reference") or payload.get("payment_intent_id"),
        )
        order.metadata["rewards"] = self.rewards.to_metadata(reward)
        order.metadata["rewards"]["consumption_id"] = result.get("consumption_id")

    async def _correct_reward(self, order: Order, payload: dict) -> None:
        if self.rewards is None or not order.metadata.get("rewards"):
            return
        reward = self.rewards.from_metadata(order.metadata["rewards"])
        if not reward.consumption_id:
            return
        amount = ceil_xof(payload.get("amount_minor", reward.discount_minor))
        await self.rewards.correct(
            reward,
            payload.get("reason", "payment_refunded"),
            amount,
            payload.get("payment_reference") or payload.get("refund_id"),
            operation_id=payload.get("refund_id") or "1",
        )
