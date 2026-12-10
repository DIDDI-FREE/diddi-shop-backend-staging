"""Ticket 245: a failed payment returns the stock, and a cancelled order cannot be retried."""
import pytest

from app_base.core.errors import ConflictError
from app_base.modules.cart.domain.entities import CartLine
from app_base.modules.cart.infra.repositories import InMemoryCartRepository
from app_base.modules.catalog.domain.entities import Product, ProductStatus
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.checkout.application.checkout_service import CheckoutApplicationService
from app_base.modules.checkout.infra.repositories import InMemoryCheckoutRepository
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from tests.test_checkout import Payment, Quote


async def _checkout():
    products = InMemoryProductRepository()
    await products.save(Product("p1", "shop-1", "A", "", 1000, "XOF", 5, "x", [], ProductStatus.PUBLISHED))
    carts = InMemoryCartRepository()
    cart = await carts.get_or_create("buyer")
    cart.lines = [CartLine("p1", "shop-1", 1)]
    orders = InMemoryOrderRepository()
    service = CheckoutApplicationService(
        carts, products, InMemoryCheckoutRepository(), orders, Quote(), Payment(), []
    )
    checkout = await service.create("buyer", "k1", {"recipient_phone": "+2250700000000"})
    return service, OrderService(orders, []), products, checkout


@pytest.mark.asyncio
async def test_payment_failed_returns_stock_once_even_if_the_callback_is_replayed():
    service, order_service, products, checkout = await _checkout()
    assert products.items["p1"].stock == 4
    for _ in range(2):
        for order_id in checkout.order_ids:
            await order_service.apply_payment_event(order_id, "payment.failed", {})
        await service.apply_payment_event(checkout.id, "payment.failed", {})
    assert products.items["p1"].stock == 5
    order = await service.orders.get(checkout.order_ids[0])
    assert order.fulfillment_status == FulfillmentStatus.CANCELLED


@pytest.mark.asyncio
async def test_retry_on_a_cancelled_order_is_refused_without_new_attempt():
    service, order_service, products, checkout = await _checkout()
    for order_id in checkout.order_ids:
        await order_service.apply_payment_event(order_id, "payment.failed", {})
    await service.apply_payment_event(checkout.id, "payment.failed", {})
    with pytest.raises(ConflictError):
        await service.retry_payment(checkout.id, "retry-2")
    assert (await service.get(checkout.id)).payment_attempt == 1
    assert products.items["p1"].stock == 5
