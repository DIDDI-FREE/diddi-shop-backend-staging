"""Paid orders the seller never confirms are cancelled and refunded after 24 h."""
from datetime import UTC, datetime, timedelta

import pytest

from app_base.modules.catalog.domain.entities import Product, ProductStatus
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository


class Financial:
    def __init__(self):
        self.refunds = []

    async def refund(self, payment_id, amount, key):
        self.refunds.append((payment_id, amount, key))
        return {"refund_id": "r1", "status": "processing"}


async def _setup(hours_old, status=FulfillmentStatus.TO_CONFIRM):
    repo = InMemoryOrderRepository()
    order = Order("o1", "s1", "c1", 1000, fulfillment_status=status, payment_status=PaymentStatus.HELD)
    order.created_at = (datetime.now(UTC) - timedelta(hours=hours_old)).isoformat()
    order.seller_confirmation_deadline = (datetime.now(UTC) - timedelta(hours=hours_old) + timedelta(hours=24)).isoformat()
    order.metadata.update({"payment_intent_id": "pi-1", "lines": [{"product_id": "p1", "quantity": 1}]})
    await repo.create(order)
    products = InMemoryProductRepository()
    await products.save(Product("p1", "s1", "I", "", 100, "XOF", 4, "m", [], ProductStatus.PUBLISHED))
    financial = Financial()
    service = FinanceService(OrderService(repo, []), InMemoryClaimRepository(), financial, products=products)
    return service, repo, products, financial


@pytest.mark.asyncio
async def test_overdue_unconfirmed_order_is_cancelled_refunded_and_its_stock_returned():
    service, repo, products, financial = await _setup(hours_old=25)
    assert await service.expire_overdue_seller_confirmations() == 1
    order = await repo.get("o1")
    assert order.fulfillment_status == FulfillmentStatus.CANCELLED
    assert order.payment_status == PaymentStatus.REFUND_PENDING
    assert order.status_history[-1]["reason"] == "seller_unresponsive"
    assert order.status_history[-1]["actor"] == "system"
    assert financial.refunds == [("pi-1", 1000, "shop:refund:o1:1")]
    assert products.items["p1"].stock == 5
    assert await service.expire_overdue_seller_confirmations() == 0
    assert len(financial.refunds) == 1


@pytest.mark.asyncio
async def test_order_inside_the_delay_is_left_alone():
    service, repo, products, financial = await _setup(hours_old=23)
    assert await service.expire_overdue_seller_confirmations() == 0
    assert (await repo.get("o1")).fulfillment_status == FulfillmentStatus.TO_CONFIRM
    assert financial.refunds == [] and products.items["p1"].stock == 4


@pytest.mark.asyncio
async def test_confirmed_order_is_never_expired():
    service, repo, _, financial = await _setup(hours_old=48, status=FulfillmentStatus.TO_PREPARE)
    assert await service.expire_overdue_seller_confirmations() == 0
    assert (await repo.get("o1")).fulfillment_status == FulfillmentStatus.TO_PREPARE
    assert financial.refunds == []


@pytest.mark.asyncio
async def test_a_failing_refund_leaves_the_order_for_the_refund_sweep_and_does_not_stop_the_loop():
    service, repo, _, financial = await _setup(hours_old=30)

    async def broken(*args):
        raise RuntimeError("DiddiPay down")

    financial.refund = broken
    assert await service.expire_overdue_seller_confirmations() == 0
    stuck = await repo.get("o1")
    assert stuck.fulfillment_status == FulfillmentStatus.CANCELLED
    assert stuck.payment_status == PaymentStatus.REFUND_PENDING
    assert "refund_operation" not in stuck.metadata
