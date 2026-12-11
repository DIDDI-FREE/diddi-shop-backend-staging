"""The shop owner lists the shop's orders by status, newest first, with their share on each."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app_base.core.auth_deps import Actor, current_actor
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.domain.financial import build_financial_snapshot
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from app_base.modules.orders.presentation.router import router as orders_router
from app_base.modules.orders.presentation.router import seller_router
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository


def _order(order_id, created_at, status=FulfillmentStatus.TO_CONFIRM, shop_id="x"):
    metadata = {"delivery_request": {"customer_user_id": "buyer-1"}, "items_total": 10_000, "delivery_fee": 500,
                "lines": [], "financial": build_financial_snapshot(
                    items_total_minor=10_000, delivery_fee_minor=500, discount_minor=0, commission_bps=1000).to_dict()}
    return Order(order_id, shop_id, "chk-1", 10_500, fulfillment_status=status, payment_status=PaymentStatus.HELD,
                 metadata=metadata, created_at=created_at)


async def _world(*orders):
    shops = InMemoryShopRepository()
    service = ShopService(shops)
    mine = await service.create("seller-1", "Mine", "Pickup", 3.8, 11.5)
    other = await service.create("seller-2", "Other", "Pickup", 3.8, 11.5)
    repository = InMemoryOrderRepository()
    for order in orders:
        order.shop_id = other.id if order.id.startswith("other") else mine.id
        await repository.create(order)
    app = FastAPI()
    app.include_router(orders_router)
    app.include_router(seller_router)
    app.state.order_repository = repository
    app.state.outbox = []
    app.state.order_service = OrderService(repository, app.state.outbox)
    app.state.shop_service = service
    return app, mine, other


def _client(app, subject="seller-1", actor_type="user"):
    app.dependency_overrides[current_actor] = lambda: Actor(subject, actor_type)
    return TestClient(app)


@pytest.mark.asyncio
async def test_the_owner_lists_every_status_newest_first_with_their_share():
    app, shop, _ = await _world(
        _order("a", "2026-12-01T10:00:00+00:00", FulfillmentStatus.DELIVERED),
        _order("b", "2026-12-03T10:00:00+00:00", FulfillmentStatus.TO_CONFIRM),
        _order("c", "2026-12-02T10:00:00+00:00", FulfillmentStatus.CANCELLED),
    )
    body = _client(app).get(f"/v1/seller/shops/{shop.id}/orders").json()
    assert [o["id"] for o in body["items"]] == ["b", "c", "a"] and body["next_cursor"] is None
    assert {o["id"]: o["seller_earnings"]["state"] for o in body["items"]} == {"b": "expected", "c": "none", "a": "credited"}
    assert all(o["seller_earnings"]["net_minor"] == 9_000 for o in body["items"])


@pytest.mark.asyncio
async def test_the_status_filter_can_be_repeated():
    app, shop, _ = await _world(
        _order("a", "2026-12-01T10:00:00+00:00", FulfillmentStatus.DELIVERED),
        _order("b", "2026-12-03T10:00:00+00:00", FulfillmentStatus.TO_CONFIRM),
        _order("c", "2026-12-02T10:00:00+00:00", FulfillmentStatus.CANCELLED),
    )
    client = _client(app)
    only = client.get(f"/v1/seller/shops/{shop.id}/orders", params={"status": "DELIVERED"}).json()
    assert [o["id"] for o in only["items"]] == ["a"]
    two = client.get(f"/v1/seller/shops/{shop.id}/orders", params=[("status", "DELIVERED"), ("status", "CANCELLED")]).json()
    assert [o["id"] for o in two["items"]] == ["c", "a"]
    assert client.get(f"/v1/seller/shops/{shop.id}/orders", params={"status": "NOPE"}).status_code == 422


@pytest.mark.asyncio
async def test_the_cursor_walks_the_pages_without_repeating_or_missing_an_order():
    app, shop, _ = await _world(*[_order(f"o{i}", f"2026-12-0{i}T10:00:00+00:00") for i in range(1, 6)])
    client = _client(app)
    seen, cursor = [], None
    for _ in range(5):
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = client.get(f"/v1/seller/shops/{shop.id}/orders", params=params).json()
        seen += [o["id"] for o in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == ["o5", "o4", "o3", "o2", "o1"]
    assert client.get(f"/v1/seller/shops/{shop.id}/orders", params={"cursor": "###"}).status_code == 422


@pytest.mark.asyncio
async def test_only_the_shops_own_orders_and_only_for_its_owner():
    app, shop, other = await _world(_order("a", "2026-12-01T10:00:00+00:00"), _order("other-1", "2026-12-02T10:00:00+00:00"))
    assert [o["id"] for o in _client(app).get(f"/v1/seller/shops/{shop.id}/orders").json()["items"]] == ["a"]
    assert _client(app, "seller-2").get(f"/v1/seller/shops/{shop.id}/orders").status_code == 403  # another seller
    assert _client(app, "buyer-1").get(f"/v1/seller/shops/{shop.id}/orders").status_code == 403  # the buyer
    assert _client(app, "support-1", "support").get(f"/v1/seller/shops/{shop.id}/orders").status_code == 403
    assert _client(app).get(f"/v1/seller/shops/{other.id}/orders").status_code == 403  # not their shop
