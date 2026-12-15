"""Orders left by a failed payment creation are cancelled; nothing is refunded that was never paid."""

import pytest

from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.orders.domain.entities import FulfillmentStatus, PaymentStatus
from tests.test_failed_payment_stock import _checkout
from tests.test_unpaid_expiry import Payments, _expiry, _old


class BrokenPayments:
    async def create_with_options(self, *args, **kwargs):
        raise RuntimeError("DiddiPay unavailable")


class Financial:
    def __init__(self, status):
        self.status = status
        self.refunds = []

    async def get_payment_intent(self, payment_intent_id):
        return {"status": self.status, "refunded_amount": 0}

    async def refund(self, payment_intent_id, amount_minor, idempotency_key):
        self.refunds.append(amount_minor)
        return {"refund_id": "refund-1", "status": "processing"}


@pytest.mark.asyncio
async def test_a_checkout_whose_payment_cannot_be_created_leaves_no_open_order():
    service, _order_service, products, first = await _checkout()
    service.payments = BrokenPayments()
    with pytest.raises(RuntimeError):
        await service.create("buyer", "k2", {"recipient_phone": "+2250700000000"})
    orders = [o for o in await service.orders.list_for_shop("shop-1") if o.checkout_id != first.id]
    assert [o.fulfillment_status for o in orders] == [FulfillmentStatus.CANCELLED]
    assert orders[0].payment_status == PaymentStatus.PENDING
    assert products.items["p1"].stock == 4  # only the first checkout still holds its unit


@pytest.mark.asyncio
async def test_the_sweep_cancels_an_old_order_that_has_no_checkout_without_restoring_stock_twice():
    service, order_service, products, checkout = await _checkout()
    await _old(service, checkout)
    order_id = checkout.order_ids[0]
    del service.checkouts.items[checkout.id]
    # the stock was already given back when the payment creation failed
    await products.apply_stock("p1", 1, f"rollback:{checkout.id}:product:p1")

    assert await _expiry(service, order_service, Payments()).expire_unpaid() == 1
    assert (await service.orders.get(order_id)).fulfillment_status == FulfillmentStatus.CANCELLED
    assert products.items["p1"].stock == 5


@pytest.mark.asyncio
@pytest.mark.parametrize(("intent", "expected"), [
    ("failed", PaymentStatus.PENDING),
    ("cancelled", PaymentStatus.PENDING),
    ("processing", PaymentStatus.REFUND_PENDING),
])
async def test_cancelling_an_unpaid_order_asks_no_refund(intent, expected):
    service, order_service, _products, checkout = await _checkout()
    financial = Financial(intent)
    finance = FinanceService(order_service, InMemoryClaimRepository(), financial)
    order = await finance.cancel(checkout.order_ids[0], "buyer_requested")
    assert order.fulfillment_status == FulfillmentStatus.CANCELLED
    assert order.payment_status == expected
    await finance.reconcile_pending_refunds()
    assert financial.refunds == []


@pytest.mark.asyncio
async def test_a_payment_that_succeeds_after_the_cancellation_is_refunded():
    service, order_service, _products, checkout = await _checkout()
    financial = Financial("processing")
    finance = FinanceService(order_service, InMemoryClaimRepository(), financial)
    order_id = checkout.order_ids[0]
    await finance.cancel(order_id, "buyer_requested")
    financial.status = "succeeded"
    await finance.reconcile_pending_refunds()
    assert len(financial.refunds) == 1


@pytest.mark.asyncio
async def test_a_waiting_refund_is_dropped_once_the_payment_has_failed():
    service, order_service, _products, checkout = await _checkout()
    financial = Financial("processing")
    finance = FinanceService(order_service, InMemoryClaimRepository(), financial)
    order_id = checkout.order_ids[0]
    await finance.cancel(order_id, "buyer_requested")
    financial.status = "failed"
    assert await finance.reconcile_pending_refunds() == 1
    assert (await service.orders.get(order_id)).payment_status == PaymentStatus.PENDING
    assert financial.refunds == []
