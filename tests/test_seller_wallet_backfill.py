"""Seller wallet W7: credit the orders delivered before the wallet existed, once."""
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.business_repositories import SqlOrderRepository
from app_base.core.platform_models import Base
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.domain.financial import build_financial_snapshot, snapshot_of
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository
from app_base.modules.wallet.application.backfill import WalletBackfillService
from app_base.modules.wallet.application.use_cases import SellerWalletService, earning_key
from app_base.modules.wallet.infra.repositories import InMemoryWalletRepository

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _order(order_id, shop_id, *, status=FulfillmentStatus.DELIVERED, payment=PaymentStatus.HELD, items=10_000,
           delivered_days_ago=10, history=True, metadata=None):
    data = {"items_total": items, "delivery_fee": 500, "rewards_discount_minor": 0}
    if delivered_days_ago is not None:
        data["delivered_at"] = (NOW - timedelta(days=delivered_days_ago)).isoformat()
    data.update(metadata or {})
    order = Order(order_id, shop_id, "c1", items + 500, fulfillment_status=status, payment_status=payment, metadata=data)
    if history:
        order.status_history.append({"from": "IN_TRANSIT", "to": "DELIVERED"})
    return order


async def _world(hold_hours=0, bps=1000, page_size=200):
    shops = InMemoryShopRepository()
    shop = await ShopService(shops).create("seller-1", "Shop", "Pickup", 3.8, 11.5)
    wallets = InMemoryWalletRepository()
    wallet = SellerWalletService(wallets, shops, funds_hold_hours=hold_hours)
    orders = InMemoryOrderRepository()
    return shop, wallets, wallet, orders, WalletBackfillService(orders, wallet, commission_bps=bps, page_size=page_size)


@pytest.mark.asyncio
async def test_a_dry_run_counts_and_writes_nothing():
    shop, wallets, _wallet, orders, backfill = await _world()
    await orders.create(_order("o1", shop.id))
    report = await backfill.run(dry_run=True, now=NOW)
    assert (report.scanned, report.credited, report.total_credited_minor) == (1, 1, 9_000)
    assert wallets.entries == [] and "financial" not in (await orders.get("o1")).metadata


@pytest.mark.asyncio
async def test_apply_gives_the_snapshot_and_credits_the_seller_share():
    shop, wallets, wallet, orders, backfill = await _world(bps=500)
    await orders.create(_order("o1", shop.id))
    report = await backfill.run(dry_run=False, now=NOW)
    assert (report.credited, report.total_credited_minor, report.commission_bps) == (1, 9_500, 500)
    snapshot = snapshot_of(await orders.get("o1"))
    assert snapshot.backfilled is True and snapshot.commission_bps == 500 and snapshot.seller_net_minor == 9_500
    assert (await wallet.get_wallet(shop.id, "seller-1")).available_balance == 9_500
    assert wallets.entries[0].metadata["backfilled"] is True


@pytest.mark.asyncio
async def test_running_it_twice_credits_nothing_twice():
    shop, wallets, wallet, orders, backfill = await _world()
    await orders.create(_order("o1", shop.id))
    await backfill.run(dry_run=False, now=NOW)
    again = await backfill.run(dry_run=False, now=NOW)
    assert (again.credited, again.already_credited) == (0, 1)
    assert len(wallets.entries) == 1 and (await wallet.get_wallet(shop.id, "seller-1")).available_balance == 9_000


@pytest.mark.asyncio
async def test_an_order_already_credited_live_is_not_credited_again():
    shop, wallets, wallet, orders, backfill = await _world()
    snapshot = build_financial_snapshot(items_total_minor=10_000, delivery_fee_minor=500, discount_minor=0, commission_bps=1000)
    live = _order("o1", shop.id, metadata={"financial": snapshot.to_dict()})
    await orders.create(live)
    await wallet.credit_delivered_order(live)
    report = await backfill.run(dry_run=False, now=NOW)
    assert (report.credited, report.already_credited) == (0, 1) and len(wallets.entries) == 1
    assert wallets.entries[0].idempotency_key == earning_key("o1")


@pytest.mark.asyncio
async def test_only_real_deliveries_that_still_hold_money_are_credited():
    shop, wallets, _wallet, orders, backfill = await _world()
    for order in [
        _order("a-delivered", shop.id),
        _order("b-closed-after-delivery", shop.id, status=FulfillmentStatus.CLOSED),
        _order("c-disputed", shop.id, status=FulfillmentStatus.DISPUTED),
        _order("d-closed-after-return", shop.id, status=FulfillmentStatus.CLOSED, history=False, delivered_days_ago=None),
        _order("e-refunded", shop.id, payment=PaymentStatus.REFUNDED),
        _order("f-refund-pending", shop.id, payment=PaymentStatus.REFUND_PENDING),
        _order("g-partial", shop.id, payment=PaymentStatus.PARTIALLY_REFUNDED),
        _order("h-never-paid", shop.id, payment=PaymentStatus.PENDING),
        _order("i-nothing-earned", shop.id, items=0),
        _order("j-no-amounts", shop.id, metadata={"items_total": None}),
        _order("k-unknown-shop", "ghost"),
        _order("l-not-delivered-yet", shop.id, status=FulfillmentStatus.IN_TRANSIT),
    ]:
        await orders.create(order)
    report = await backfill.run(dry_run=False, now=NOW)
    assert sorted(e.order_id for e in wallets.entries) == ["a-delivered", "b-closed-after-delivery", "c-disputed"]
    assert report.scanned == 11  # the in-transit order is not even read
    assert report.skipped == {
        "never_delivered": 1, "refunded": 2, "partially_refunded_needs_review": 1, "never_paid": 1,
        "nothing_earned": 1, "no_amounts_to_rebuild_snapshot": 1, "unknown_shop": 1,
    }
    assert report.needs_review == ["g-partial"]


@pytest.mark.asyncio
async def test_the_hold_delay_counts_from_the_delivery_date():
    shop, wallets, wallet, orders, backfill = await _world(hold_hours=72)
    await orders.create(_order("old", shop.id, delivered_days_ago=10))
    await orders.create(_order("recent", shop.id, delivered_days_ago=1))
    await backfill.run(dry_run=False, now=NOW)
    kinds = {e.order_id: e.entry_type.value for e in wallets.entries}
    assert kinds == {"old": "order_available", "recent": "order_pending"}
    current = await wallet.get_wallet(shop.id, "seller-1")
    assert (current.available_balance, current.pending_balance) == (9_000, 9_000)


@pytest.mark.asyncio
async def test_every_page_is_read():
    shop, wallets, _wallet, orders, backfill = await _world(page_size=2)
    for i in range(5):
        await orders.create(_order(f"o{i}", shop.id))
    report = await backfill.run(dry_run=False, now=NOW)
    assert (report.scanned, report.credited) == (5, 5) and len(wallets.entries) == 5


@pytest_asyncio.fixture
async def sql_orders():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield SqlOrderRepository(async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


@pytest.mark.asyncio
async def test_the_sql_listing_is_paged_by_id_and_filtered_by_status(sql_orders):
    for order_id, status in [("a", FulfillmentStatus.DELIVERED), ("b", FulfillmentStatus.IN_TRANSIT),
                             ("c", FulfillmentStatus.CLOSED), ("d", FulfillmentStatus.DELIVERED)]:
        await sql_orders.create(Order(order_id, "shop", "c1", 100, fulfillment_status=status))
    wanted = [FulfillmentStatus.DELIVERED, FulfillmentStatus.CLOSED]
    assert [o.id for o in await sql_orders.list_page(statuses=wanted, limit=2)] == ["a", "c"]
    assert [o.id for o in await sql_orders.list_page(statuses=wanted, after_id="c", limit=2)] == ["d"]
