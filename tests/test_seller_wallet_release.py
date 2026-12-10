"""Seller wallet W5: held earnings become available when their delay ends, unless a claim is open."""
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.platform_models import Base
from app_base.modules.claims.domain.entities import Claim
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.domain.financial import build_financial_snapshot
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository
from app_base.modules.wallet.application.use_cases import SellerWalletService, earning_key
from app_base.modules.wallet.domain.entities import WalletEntryType
from app_base.modules.wallet.infra.repositories import InMemoryWalletRepository, SqlWalletRepository

DELIVERED = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _order(shop_id, order_id="o1", items=10_000, delivered=DELIVERED):
    snapshot = build_financial_snapshot(items_total_minor=items, delivery_fee_minor=500, discount_minor=0, commission_bps=1000)
    return Order(order_id, shop_id, "c1", items + 500, fulfillment_status=FulfillmentStatus.DELIVERED,
                 payment_status=PaymentStatus.HELD,
                 metadata={"financial": snapshot.to_dict(), "delivered_at": delivered.isoformat()})


async def _world(hold_hours=72):
    shops = InMemoryShopRepository()
    shop = await ShopService(shops).create("seller-1", "Shop", "Pickup", 3.8, 11.5)
    repository = InMemoryWalletRepository()
    claims = InMemoryClaimRepository()
    service = SellerWalletService(repository, shops, funds_hold_hours=hold_hours, claims=claims)
    return shop, repository, claims, service


async def _balances(service, shop):
    wallet = await service.get_wallet(shop.id, "seller-1")
    return wallet.pending_balance, wallet.available_balance


@pytest.mark.asyncio
async def test_a_held_credit_records_when_it_will_be_released():
    shop, repository, _claims, service = await _world(hold_hours=72)
    await service.credit_delivered_order(_order(shop.id), now=DELIVERED)
    assert repository.entries[0].metadata["release_at"] == (DELIVERED + timedelta(hours=72)).isoformat()
    assert await _balances(service, shop) == (9_000, 0)


@pytest.mark.asyncio
async def test_nothing_moves_before_the_delay_then_everything_does():
    shop, repository, _claims, service = await _world()
    await service.credit_delivered_order(_order(shop.id), now=DELIVERED)
    assert await service.release_due_funds(now=DELIVERED + timedelta(hours=71)) == 0
    assert await _balances(service, shop) == (9_000, 0)
    assert await service.release_due_funds(now=DELIVERED + timedelta(hours=72)) == 1
    assert await _balances(service, shop) == (0, 9_000)
    line = repository.entries[-1]
    assert line.entry_type == WalletEntryType.ORDER_RELEASED and line.order_id == "o1" and line.amount_minor == 9_000


@pytest.mark.asyncio
async def test_a_second_sweep_releases_nothing_more():
    shop, repository, _claims, service = await _world()
    await service.credit_delivered_order(_order(shop.id), now=DELIVERED)
    later = DELIVERED + timedelta(days=5)
    assert await service.release_due_funds(now=later) == 1
    assert await service.release_due_funds(now=later) == 0
    assert len([e for e in repository.entries if e.entry_type == WalletEntryType.ORDER_RELEASED]) == 1
    assert await _balances(service, shop) == (0, 9_000)


@pytest.mark.asyncio
async def test_an_open_claim_keeps_the_money_held_until_it_is_decided():
    shop, _repository, claims, service = await _world()
    await service.credit_delivered_order(_order(shop.id), now=DELIVERED)
    claim = Claim("c-1", "o1", "buyer", "broken", None)
    await claims.save(claim)
    later = DELIVERED + timedelta(days=5)
    assert await service.release_due_funds(now=later) == 0
    assert await _balances(service, shop) == (9_000, 0)
    claim.status = type(claim.status)("decided")
    await claims.save(claim)
    assert await service.release_due_funds(now=later) == 1
    assert await _balances(service, shop) == (0, 9_000)


@pytest.mark.asyncio
async def test_a_refund_before_the_release_leaves_only_the_rest_to_release():
    shop, _repository, _claims, service = await _world()
    order = _order(shop.id)
    await service.credit_delivered_order(order, now=DELIVERED)
    await service.reverse_for_refund(order, 3_000, "op-1")  # 2 572 taken from pending
    assert await _balances(service, shop) == (9_000 - 2_572, 0)
    assert await service.release_due_funds(now=DELIVERED + timedelta(days=5)) == 1
    assert await _balances(service, shop) == (0, 9_000 - 2_572)


@pytest.mark.asyncio
async def test_a_refund_after_the_release_comes_from_available():
    shop, _repository, _claims, service = await _world()
    order = _order(shop.id)
    await service.credit_delivered_order(order, now=DELIVERED)
    await service.release_due_funds(now=DELIVERED + timedelta(days=5))
    await service.reverse_for_refund(order, 10_500, "op-1")
    assert await _balances(service, shop) == (0, 0)
    assert await service.release_due_funds(now=DELIVERED + timedelta(days=6)) == 0


@pytest.mark.asyncio
async def test_a_fully_refunded_held_order_has_nothing_left_to_release():
    shop, _repository, _claims, service = await _world()
    order = _order(shop.id)
    await service.credit_delivered_order(order, now=DELIVERED)
    await service.reverse_for_refund(order, 10_500, "op-1")
    assert await service.release_due_funds(now=DELIVERED + timedelta(days=5)) == 0


@pytest.mark.asyncio
async def test_an_earning_without_a_stored_release_date_falls_back_to_its_creation_plus_the_delay():
    shop, repository, _claims, service = await _world(hold_hours=24)
    await repository.apply_entry(shop.id, "seller-1", WalletEntryType.ORDER_PENDING, 900,
                                 idempotency_key=earning_key("old"), pending_delta=900, order_id="old")
    assert await service.release_due_funds(now=datetime.now(UTC) + timedelta(hours=23)) == 0
    assert await service.release_due_funds(now=datetime.now(UTC) + timedelta(hours=25)) == 1
    assert await _balances(service, shop) == (0, 900)


@pytest.mark.asyncio
async def test_orders_are_released_independently():
    shop, _repository, _claims, service = await _world(hold_hours=48)
    await service.credit_delivered_order(_order(shop.id, "early"), now=DELIVERED)
    later = DELIVERED + timedelta(days=1)
    await service.credit_delivered_order(_order(shop.id, "late", items=2_000, delivered=later), now=later)
    assert await service.release_due_funds(now=DELIVERED + timedelta(hours=50)) == 1
    assert await _balances(service, shop) == (1_800, 9_000)


@pytest_asyncio.fixture
async def sql_repository():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield SqlWalletRepository(async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


@pytest.mark.asyncio
async def test_sql_lists_only_orders_that_still_hold_money(sql_repository):
    shops = InMemoryShopRepository()
    shop = await ShopService(shops).create("seller-1", "Shop", "Pickup", 3.8, 11.5)
    service = SellerWalletService(sql_repository, shops, funds_hold_hours=48)
    for order_id in ("a", "b", "c"):
        await service.credit_delivered_order(_order(shop.id, order_id), now=DELIVERED)
    await service.reverse_for_refund(_order(shop.id, "b"), 10_500, "op")        # all taken back from pending
    await service.release_due_funds(now=DELIVERED + timedelta(days=5), limit=1)   # releases "a" only
    pending = {p.order_id: p.pending_minor for p in await sql_repository.list_pending_orders()}
    assert pending == {"c": 9_000}
    assert await service.release_due_funds(now=DELIVERED + timedelta(days=5)) == 1
    assert await sql_repository.list_pending_orders() == []
    assert (await sql_repository.get_by_shop(shop.id)).available_balance == 18_000 - 0
