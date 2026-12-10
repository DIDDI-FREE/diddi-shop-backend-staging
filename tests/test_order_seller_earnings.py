"""The shop owner sees what they earn on an order; the buyer and operators never do."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app_base.core.api_contracts import order_response, seller_earnings
from app_base.core.auth_deps import Actor, current_actor
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.domain.financial import build_financial_snapshot
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from app_base.modules.orders.presentation.router import router as orders_router
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository


def _order(order_id, shop_id, *, status=FulfillmentStatus.TO_CONFIRM, payment=PaymentStatus.HELD, items=10_000,
           discount=0, snapshot=True):
    metadata = {"delivery_request": {"customer_user_id": "buyer-1"}, "items_total": items, "delivery_fee": 500,
                "rewards_discount_minor": discount, "lines": []}
    if snapshot:
        metadata["financial"] = build_financial_snapshot(
            items_total_minor=items, delivery_fee_minor=500, discount_minor=discount, commission_bps=1000).to_dict()
    return Order(order_id, shop_id, "chk-1", items + 500 - discount, fulfillment_status=status,
                 payment_status=payment, metadata=metadata)


async def _world(*orders):
    shops = InMemoryShopRepository()
    shop = await ShopService(shops).create("seller-1", "Shop", "Pickup", 3.8, 11.5)
    repository = InMemoryOrderRepository()
    for order in orders:
        order.shop_id = shop.id
        await repository.create(order)
    app = FastAPI()
    app.include_router(orders_router)
    app.state.order_repository = repository
    app.state.outbox = []
    app.state.order_service = OrderService(repository, app.state.outbox)
    app.state.shop_service = ShopService(shops)
    return app, shop


def _client(app, subject, actor_type="user"):
    app.dependency_overrides[current_actor] = lambda: Actor(subject, actor_type)
    return TestClient(app)


@pytest.mark.asyncio
async def test_the_owner_sees_the_share_with_the_commission():
    app, _shop = await _world(_order("o1", "x"))
    body = _client(app, "seller-1").get("/v1/orders/o1").json()
    assert body["seller_earnings"] == {"items_total_minor": 10_000, "commission_bps": 1000,
                                       "commission_minor": 1_000, "net_minor": 9_000, "state": "expected"}
    assert body["total_minor"] == 10_500  # what the buyer pays is untouched


@pytest.mark.asyncio
async def test_the_buyer_never_sees_it_nor_any_trace_of_the_commission():
    app, _shop = await _world(_order("o1", "x"))
    response = _client(app, "buyer-1").get("/v1/orders/o1")
    assert response.status_code == 200 and response.json()["seller_earnings"] is None
    assert "commission" not in response.text and "net_minor" not in response.text


@pytest.mark.asyncio
async def test_an_operator_reading_the_order_does_not_get_it_either():
    app, _shop = await _world(_order("o1", "x"))
    assert _client(app, "op-1", "support").get("/v1/orders/o1").json()["seller_earnings"] is None


@pytest.mark.asyncio
async def test_the_buyers_own_list_has_no_earnings_but_the_seller_queue_has():
    app, _shop = await _world(_order("o1", "x"), _order("o2", "x", items=2_000))
    # `list_for_customer` is the buyer's checkout history: give it the orders
    class Checkouts:
        async def list_for_customer(self, _customer):
            return [type("C", (), {"order_ids": ["o1", "o2"]})()]
    app.state.checkout_repository = Checkouts()
    assert all(item["seller_earnings"] is None for item in _client(app, "buyer-1").get("/v1/orders").json()["items"])
    queue = _client(app, "seller-1").get("/v1/orders/seller/to-confirm").json()["items"]
    assert sorted(item["seller_earnings"]["net_minor"] for item in queue) == [1_800, 9_000]


@pytest.mark.asyncio
async def test_the_seller_actions_answer_with_the_earnings():
    app, _shop = await _world(_order("o1", "x"))
    body = _client(app, "seller-1").post("/v1/orders/o1/confirm").json()
    assert body["fulfillment_status"] == "TO_PREPARE" and body["seller_earnings"]["net_minor"] == 9_000


@pytest.mark.asyncio
async def test_a_stranger_is_refused_as_before():
    app, _shop = await _world(_order("o1", "x"))
    assert _client(app, "someone-else").get("/v1/orders/o1").status_code == 403


@pytest.mark.parametrize("status,payment,state", [
    (FulfillmentStatus.PAYMENT_PENDING, PaymentStatus.PENDING, "expected"),
    (FulfillmentStatus.TO_CONFIRM, PaymentStatus.HELD, "expected"),
    (FulfillmentStatus.IN_TRANSIT, PaymentStatus.HELD, "expected"),
    (FulfillmentStatus.DELIVERED, PaymentStatus.HELD, "credited"),
    (FulfillmentStatus.DISPUTED, PaymentStatus.HELD, "credited"),
    (FulfillmentStatus.CLOSED, PaymentStatus.RELEASED, "credited"),
    (FulfillmentStatus.CANCELLED, PaymentStatus.REFUND_PENDING, "none"),
    (FulfillmentStatus.CANCELLED, PaymentStatus.PENDING, "none"),
    (FulfillmentStatus.CLOSED, PaymentStatus.REFUNDED, "none"),
    (FulfillmentStatus.RETURNED, PaymentStatus.REFUND_PENDING, "none"),
    (FulfillmentStatus.FAILED, PaymentStatus.HELD, "none"),
])
def test_the_state_follows_the_life_of_the_order(status, payment, state):
    assert seller_earnings(_order("o", "s", status=status, payment=payment))["state"] == state


def test_a_rewards_discount_lowers_what_the_buyer_pays_not_the_sellers_share():
    plain = seller_earnings(_order("o", "s"))
    discounted = seller_earnings(_order("o", "s", discount=3_000))
    assert plain["net_minor"] == discounted["net_minor"] == 9_000


def test_an_order_without_a_snapshot_has_no_earnings_until_the_backfill():
    legacy = _order("o", "s", snapshot=False)
    assert seller_earnings(legacy) is None
    assert order_response(legacy, seller_view=True)["seller_earnings"] is None


def test_the_default_view_is_the_buyers():
    assert order_response(_order("o", "s"))["seller_earnings"] is None
    assert order_response(_order("o", "s"), seller_view=True)["seller_earnings"]["net_minor"] == 9_000
