"""Tickets 653 (the cart keeps what was paid) and 604 (a cancelled delivery still shown as requested)."""
import pytest

from app_base.modules.cart.domain.entities import CartLine
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.delivery.domain.entities import DeliveryProjection, DeliveryStatus
from app_base.modules.delivery.infra.repositories import InMemoryDeliveryRepository
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from tests.test_failed_payment_stock import _checkout


@pytest.mark.asyncio
async def test_a_paid_checkout_takes_what_was_bought_out_of_the_cart_once():
    service, _orders, _products, checkout = await _checkout()
    cart = await service.carts.get_or_create("buyer")
    cart.lines.append(CartLine("p2", "shop-1", 1))  # something else, not bought
    await service.carts.save(cart)
    await service.apply_payment_event(checkout.id, "payment.succeeded", {})
    assert [line.product_id for line in (await service.carts.get_or_create("buyer")).lines] == ["p2"]
    cart.lines.append(CartLine("p1", "shop-1", 1))  # put back on purpose, then the callback is replayed
    await service.carts.save(cart)
    await service.apply_payment_event(checkout.id, "payment.succeeded", {})
    assert "p1" in [line.product_id for line in (await service.carts.get_or_create("buyer")).lines]


@pytest.mark.asyncio
async def test_a_failed_payment_leaves_the_cart_as_it_is():
    service, _orders, _products, checkout = await _checkout()
    await service.apply_payment_event(checkout.id, "payment.failed", {})
    assert [line.product_id for line in (await service.carts.get_or_create("buyer")).lines] == ["p1"]


class Diddisend:
    async def cancel_delivery(self, delivery_id, idempotency_key):
        return None


class Financial:
    async def refund(self, *args):
        return None


@pytest.mark.asyncio
async def test_cancelling_a_requested_delivery_shows_it_cancelled_without_its_pin():
    from app_base.modules.orders.application.services import OrderService

    orders = InMemoryOrderRepository()
    order = Order("o1", "s1", "c1", 1000, fulfillment_status=FulfillmentStatus.READY_FOR_PICKUP,
                  payment_status=PaymentStatus.HELD)
    order.delivery_id = "d1"
    await orders.create(order)
    deliveries = InMemoryDeliveryRepository()
    await deliveries.save(DeliveryProjection("d1", "o1", DeliveryStatus.REQUESTED, dropoff_code="064319"))
    service = FinanceService(OrderService(orders, []), InMemoryClaimRepository(), Financial(),
                             delivery=Diddisend(), deliveries=deliveries)
    await service.cancel("o1", "buyer_requested")
    shown = await deliveries.get_by_order("o1")
    assert (shown.status, shown.dropoff_code) == (DeliveryStatus.CANCELLED, None)
