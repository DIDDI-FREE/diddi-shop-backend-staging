"""Orders never paid expire, a cancelled payment frees the stock, a late payment is refunded."""
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app_base.integrations.checkout_ports import DiddiPayPaymentIntentPort
from app_base.modules.checkout.application.expiry import UnpaidOrderExpiryService
from app_base.modules.checkout.domain.entities import CheckoutStatus
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, PaymentStatus
from tests.test_failed_payment_stock import _checkout


class Payments:
    def __init__(self, outcome="cancelled"):
        self.outcome = outcome
        self.calls = []

    async def cancel_unpaid(self, intent_id, key):
        self.calls.append((intent_id, key))
        return self.outcome


async def _old(service, checkout, minutes=45):
    for order_id in checkout.order_ids:
        order = await service.orders.get(order_id)
        order.created_at = (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()
        await service.orders.save(order)


def _expiry(service, order_service, payments):
    return UnpaidOrderExpiryService(service.orders, service, order_service, payments, 30)


@pytest.mark.asyncio
async def test_payment_cancelled_cancels_the_order_frees_the_stock_and_fails_the_checkout():
    service, order_service, products, checkout = await _checkout()
    for order_id in checkout.order_ids:
        await order_service.apply_payment_event(order_id, "payment.cancelled", {})
    await service.apply_payment_event(checkout.id, "payment.cancelled", {})
    assert (await service.orders.get(checkout.order_ids[0])).fulfillment_status == FulfillmentStatus.CANCELLED
    assert (await service.get(checkout.id)).status == CheckoutStatus.PAYMENT_FAILED
    assert products.items["p1"].stock == 5


@pytest.mark.asyncio
async def test_unpaid_order_past_the_delay_is_expired_once_its_intent_is_cancelled():
    service, order_service, products, checkout = await _checkout()
    await _old(service, checkout)
    payments = Payments("cancelled")
    assert await _expiry(service, order_service, payments).expire_unpaid() == 1
    assert (await service.orders.get(checkout.order_ids[0])).fulfillment_status == FulfillmentStatus.CANCELLED
    assert products.items["p1"].stock == 5
    assert payments.calls == [(checkout.payment_intent_id, f"shop:expire-payment:{checkout.id}:1")]
    assert await _expiry(service, order_service, payments).expire_unpaid() == 0


@pytest.mark.asyncio
async def test_recent_order_is_left_alone():
    service, order_service, products, _checkout_unused = await _checkout()
    payments = Payments()
    assert await _expiry(service, order_service, payments).expire_unpaid() == 0
    assert payments.calls == []
    assert products.items["p1"].stock == 4


@pytest.mark.asyncio
async def test_customer_still_approving_keeps_the_order():
    service, order_service, products, checkout = await _checkout()
    await _old(service, checkout)
    assert await _expiry(service, order_service, Payments("busy")).expire_unpaid() == 0
    assert (await service.orders.get(checkout.order_ids[0])).fulfillment_status == FulfillmentStatus.PAYMENT_PENDING
    assert products.items["p1"].stock == 4


@pytest.mark.asyncio
async def test_paid_intent_with_a_missed_callback_confirms_instead_of_cancelling():
    service, order_service, _products, checkout = await _checkout()
    await _old(service, checkout)
    assert await _expiry(service, order_service, Payments("paid")).expire_unpaid() == 0
    order = await service.orders.get(checkout.order_ids[0])
    assert order.fulfillment_status == FulfillmentStatus.TO_CONFIRM
    assert order.payment_status == PaymentStatus.HELD
    assert (await service.get(checkout.id)).status == CheckoutStatus.PAYMENT_SUCCEEDED


@pytest.mark.asyncio
async def test_old_failed_checkout_with_a_pending_order_is_cancelled_without_calling_diddipay():
    service, order_service, products, checkout = await _checkout()
    checkout.status = CheckoutStatus.PAYMENT_FAILED
    await service.checkouts.save(checkout)
    await _old(service, checkout)
    payments = Payments()
    assert await _expiry(service, order_service, payments).expire_unpaid() == 1
    assert payments.calls == []
    assert products.items["p1"].stock == 5


class Financial:
    def __init__(self):
        self.refunds = []

    async def refund(self, payment_id, amount, key):
        self.refunds.append((payment_id, amount, key))
        return {"refund_id": "r1", "status": "processing"}

    async def get_payment_intent(self, payment_id):
        return {"refunded_amount": 0}


@pytest.mark.asyncio
async def test_late_payment_on_a_cancelled_order_is_refunded_and_never_held():
    service, order_service, _products, checkout = await _checkout()
    await _old(service, checkout)
    await _expiry(service, order_service, Payments("cancelled")).expire_unpaid()
    order_id = checkout.order_ids[0]
    await order_service.apply_payment_event(order_id, "payment.succeeded", {"payment_intent_id": "pi-late"})
    await service.apply_payment_event(checkout.id, "payment.succeeded", {"payment_intent_id": "pi-late"})
    order = await service.orders.get(order_id)
    assert order.fulfillment_status == FulfillmentStatus.CANCELLED
    assert order.payment_status == PaymentStatus.REFUND_PENDING
    assert (await service.get(checkout.id)).status == CheckoutStatus.PAYMENT_FAILED
    financial = Financial()
    finance = FinanceService(OrderService(service.orders, []), InMemoryClaimRepository(), financial)
    await finance.reconcile_pending_refunds()
    assert len(financial.refunds) == 1 and financial.refunds[0][1] == order.total_minor


class Adapter:
    def __init__(self, cancel_status=200, intent_status="requires_action"):
        self.cancel_status = cancel_status
        self.intent_status = intent_status

    async def cancel_payment_intent(self, intent_id, key):
        request = httpx.Request("POST", "https://pay.example/cancel")
        response = httpx.Response(self.cancel_status, request=request)
        response.raise_for_status()
        return {}

    async def get_payment_intent(self, intent_id):
        return {"status": self.intent_status}


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_status,intent_status,expected", [
    (200, "x", "cancelled"), (404, "x", "gone"),
    (409, "cancelled", "cancelled"), (409, "failed", "failed"),
    (409, "succeeded", "paid"), (409, "refunded", "paid"),
    (409, "processing", "busy"), (409, "requires_action", "busy"),
])
async def test_diddipay_port_maps_the_cancel_answer(cancel_status, intent_status, expected):
    port = DiddiPayPaymentIntentPort(Adapter(cancel_status, intent_status))
    assert await port.cancel_unpaid("pi-1", "key") == expected


@pytest.mark.asyncio
async def test_diddipay_port_does_not_hide_a_server_error():
    with pytest.raises(httpx.HTTPStatusError):
        await DiddiPayPaymentIntentPort(Adapter(503)).cancel_unpaid("pi-1", "key")
