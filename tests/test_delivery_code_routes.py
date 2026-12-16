"""Ticket 247 through the real routes and SQL repositories."""
import pytest

from app_base.core.auth_deps import Actor
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.finance.application.use_cases import FinanceService
from tests.test_payment_webhook_sql import payment_event, signed_post, webhook_api


def delivery_event(event_type):
    return {
        "event_id": event_type, "event_type": event_type, "delivery_id": "delivery-test",
        "source_service": "diddisend", "occurred_at": "2026-12-03T13:00:00Z",
        "order_reference": "shop-order:order", "status": event_type.removeprefix("delivery."), "data": {},
    }


async def _ready(env):
    async def create_delivery(command, payload):
        return {"delivery": {"id": "delivery-test", "status": "created"},
                "pins": {"pickup_pin": "1111", "delivery_pin": "4242"}}
    env.sender.create_delivery = create_delivery
    assert (await signed_post(env.client, "diddipay", payment_event())).status_code == 200
    env.actor.value = Actor("seller", "user")
    assert (await env.client.post("/v1/orders/order/confirm")).status_code == 200
    assert (await env.client.post("/v1/orders/order/ready")).status_code == 200


@pytest.mark.asyncio
async def test_buyer_sees_dropoff_code_seller_does_not_and_code_survives_events():
    async with webhook_api() as env:
        await _ready(env)
        for event_type in ("delivery.picked_up", "delivery.in_transit"):
            assert (await signed_post(env.client, "diddisend", delivery_event(event_type))).status_code == 200
        env.actor.value = Actor("buyer", "user")
        assert (await env.client.get("/v1/deliveries/orders/order")).json()["dropoff_code"] == "4242"
        env.actor.value = Actor("seller", "user")
        assert (await env.client.get("/v1/deliveries/orders/order")).json()["dropoff_code"] is None
        env.actor.value = Actor("ops", "admin")
        assert (await env.client.get("/v1/deliveries/orders/order")).json()["dropoff_code"] == "4242"


@pytest.mark.asyncio
async def test_no_courier_found_webhook_cancels_order_and_requests_refund():
    async with webhook_api() as env:
        refunds = []

        class Financial:
            async def refund(self, payment_id, amount, key):
                refunds.append((payment_id, amount, key))

        env.app.state.finance_service = FinanceService(
            env.app.state.order_service, InMemoryClaimRepository(), Financial())
        await _ready(env)
        response = await signed_post(env.client, "diddisend", delivery_event("delivery.no_courier_found"))
        assert response.status_code == 200, response.text
        order = await env.orders.get("order")
        assert order.fulfillment_status.value == "CANCELLED"
        assert order.status_history[-1]["actor"] == "diddisend"
        assert order.payment_status.value == "REFUND_PENDING"
        assert len(refunds) == 1
        env.actor.value = Actor("buyer", "user")
        assert (await env.client.get("/v1/deliveries/orders/order")).json()["status"] == "no_courier_found"
