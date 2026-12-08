"""Seller wallet W2: the ledger, the credit at delivery, the read routes."""
import asyncio
import os

import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.auth_deps import Actor, current_actor
from app_base.core.errors import ConflictError, NotFoundError
from app_base.core.platform_models import Base
from app_base.modules.delivery.application.use_cases import DeliveryService
from app_base.modules.delivery.infra.repositories import InMemoryDeliveryRepository
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.domain.financial import build_financial_snapshot
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository
from app_base.modules.wallet.application.use_cases import SellerWalletService, earning_key
from app_base.modules.wallet.domain.entities import SellerWallet, WalletEntryType
from app_base.modules.wallet.infra.repositories import InMemoryWalletRepository, SqlWalletRepository
from app_base.modules.wallet.presentation.router import router as wallet_router


def _order(order_id="o1", shop_id="shop", items=10_000, with_snapshot=True):
    metadata = {}
    if with_snapshot:
        snapshot = build_financial_snapshot(
            items_total_minor=items, delivery_fee_minor=500, discount_minor=0, commission_bps=1000
        )
        metadata["financial"] = snapshot.to_dict()
    return Order(order_id, shop_id, "c1", items + 500, fulfillment_status=FulfillmentStatus.IN_TRANSIT,
                 payment_status=PaymentStatus.HELD, metadata=metadata)


async def _world(hold_hours=0, repository=None):
    shops = InMemoryShopRepository()
    shop = await ShopService(shops).create("seller-1", "Shop", "Pickup", 3.8, 11.5)
    wallets = repository or InMemoryWalletRepository()
    wallet_service = SellerWalletService(wallets, shops, funds_hold_hours=hold_hours)
    orders = InMemoryOrderRepository()
    delivery = DeliveryService(InMemoryDeliveryRepository(), None, OrderService(orders, []), wallet=wallet_service)
    return shop, wallets, wallet_service, orders, delivery


async def _deliver(orders, delivery, order):
    await orders.create(order)
    await delivery.apply_event(order.id, "delivery.delivered", {"delivery_id": f"d-{order.id}"})


@pytest.mark.asyncio
async def test_delivery_credits_the_seller_share_available_at_once_without_hold():
    shop, wallets, service, orders, delivery = await _world()
    await _deliver(orders, delivery, _order(shop_id=shop.id))
    wallet = await service.get_wallet(shop.id, "seller-1")
    assert (wallet.pending_balance, wallet.available_balance, wallet.reserved_balance) == (0, 9_000, 0)
    (entry,) = wallets.entries
    assert entry.entry_type == WalletEntryType.ORDER_AVAILABLE and entry.order_id == "o1"
    assert entry.metadata["commission_minor"] == 1_000 and entry.metadata["items_total_minor"] == 10_000
    assert entry.idempotency_key == earning_key("o1")


@pytest.mark.asyncio
async def test_with_a_hold_delay_the_money_waits_in_pending():
    shop, _wallets, service, orders, delivery = await _world(hold_hours=48)
    await _deliver(orders, delivery, _order(shop_id=shop.id))
    wallet = await service.get_wallet(shop.id, "seller-1")
    assert (wallet.pending_balance, wallet.available_balance) == (9_000, 0)
    assert (await service.list_entries(shop.id, "seller-1"))[0].entry_type == WalletEntryType.ORDER_PENDING


@pytest.mark.asyncio
async def test_a_replayed_delivery_credits_once():
    shop, wallets, service, orders, delivery = await _world()
    order = _order(shop_id=shop.id)
    await _deliver(orders, delivery, order)
    fresh = await orders.get("o1")
    fresh.fulfillment_status = FulfillmentStatus.IN_TRANSIT  # DiddiSend sends the webhook again
    await orders.save(fresh)
    await delivery.apply_event("o1", "delivery.delivered", {"delivery_id": "d-o1"})
    assert len(wallets.entries) == 1
    assert (await service.get_wallet(shop.id, "seller-1")).available_balance == 9_000


@pytest.mark.asyncio
async def test_an_order_without_snapshot_is_not_credited_with_a_guess(caplog):
    shop, wallets, _service, orders, delivery = await _world()
    with caplog.at_level("WARNING", logger="diddi_shop.wallet"):
        await _deliver(orders, delivery, _order(shop_id=shop.id, with_snapshot=False))
    assert wallets.entries == []
    assert any("credit_skipped_no_snapshot" in record.getMessage() for record in caplog.records)


@pytest.mark.asyncio
async def test_an_order_that_earns_nothing_writes_no_line():
    shop, wallets, _service, orders, delivery = await _world()
    await _deliver(orders, delivery, _order(shop_id=shop.id, items=0))
    assert wallets.entries == []


@pytest.mark.asyncio
async def test_orders_accumulate_and_the_ledger_lists_newest_first_and_by_order():
    shop, _wallets, service, orders, delivery = await _world()
    await _deliver(orders, delivery, _order("o1", shop.id, items=10_000))
    await _deliver(orders, delivery, _order("o2", shop.id, items=2_000))
    assert (await service.get_wallet(shop.id, "seller-1")).available_balance == 9_000 + 1_800
    assert [e.order_id for e in await service.list_entries(shop.id, "seller-1")] == ["o2", "o1"]
    assert [e.order_id for e in await service.list_entries(shop.id, "seller-1", order_id="o1")] == ["o1"]
    assert len(await service.list_entries(shop.id, "seller-1", limit=1)) == 1


@pytest.mark.asyncio
async def test_only_the_owner_reads_a_wallet_and_an_untouched_wallet_is_empty():
    shop, _wallets, service, _orders, _delivery = await _world()
    empty = await service.get_wallet(shop.id, "seller-1")
    assert (empty.pending_balance, empty.available_balance, empty.reserved_balance) == (0, 0, 0)
    with pytest.raises(ConflictError):
        await service.get_wallet(shop.id, "intruder")
    with pytest.raises(ConflictError):
        await service.list_entries(shop.id, "intruder")
    with pytest.raises(NotFoundError):
        await service.get_wallet("missing", "seller-1")


def test_pending_and_reserved_never_go_negative_but_available_may():
    wallet = SellerWallet("shop", "seller-1")
    wallet.apply(available_delta=-500)
    assert wallet.available_balance == -500
    with pytest.raises(ValueError):
        wallet.apply(pending_delta=-1)
    with pytest.raises(ValueError):
        wallet.apply(reserved_delta=-1)


@pytest.mark.asyncio
async def test_concurrent_deliveries_of_the_same_order_credit_once():
    repository = InMemoryWalletRepository()
    results = await asyncio.gather(*[
        repository.apply_entry("shop", "seller-1", WalletEntryType.ORDER_AVAILABLE, 900,
                               idempotency_key="k", available_delta=900) for _ in range(10)
    ])
    assert sum(result is not None for result in results) == 1
    assert (await repository.get_by_shop("shop")).available_balance == 900


@pytest_asyncio.fixture
async def sql_repository():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield SqlWalletRepository(async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


@pytest.mark.asyncio
async def test_sql_repository_credits_once_and_keeps_the_ledger(sql_repository):
    first = await sql_repository.apply_entry(
        "shop", "seller-1", WalletEntryType.ORDER_AVAILABLE, 900, idempotency_key="k1",
        available_delta=900, order_id="o1", metadata={"commission_bps": 1000})
    again = await sql_repository.apply_entry(
        "shop", "seller-1", WalletEntryType.ORDER_AVAILABLE, 900, idempotency_key="k1", available_delta=900)
    assert first is not None and again is None
    wallet = await sql_repository.get_by_shop("shop")
    assert (wallet.owner_id, wallet.available_balance) == ("seller-1", 900)
    (entry,) = await sql_repository.list_entries("shop")
    assert entry.order_id == "o1" and entry.metadata == {"commission_bps": 1000}
    assert await sql_repository.list_entries("shop", order_id="other") == []


@pytest.mark.asyncio
async def test_sql_repository_allows_a_negative_available_balance_but_refuses_a_negative_pending(sql_repository):
    await sql_repository.apply_entry("shop", "s", WalletEntryType.ORDER_AVAILABLE, 100, idempotency_key="a",
                                     available_delta=100)
    await sql_repository.apply_entry("shop", "s", WalletEntryType.ORDER_AVAILABLE, 300, idempotency_key="b",
                                     available_delta=-300)
    assert (await sql_repository.get_by_shop("shop")).available_balance == -200
    with pytest.raises(ValueError):
        await sql_repository.apply_entry("shop", "s", WalletEntryType.ORDER_PENDING, 1, idempotency_key="c",
                                         pending_delta=-1)
    assert len(await sql_repository.list_entries("shop")) == 2  # the refused line was rolled back


POSTGRES_URL = os.getenv("DIDDI_SHOP_TEST_POSTGRES_URL", "")


@pytest.mark.asyncio
@pytest.mark.skipif(not POSTGRES_URL, reason="needs a disposable PostgreSQL (DIDDI_SHOP_TEST_POSTGRES_URL)")
async def test_postgres_concurrent_first_credits_make_one_wallet_and_credit_each_key_once():
    assert "shop_test" in POSTGRES_URL, "refusing to run against a database that is not the disposable test one"
    engine = create_async_engine(POSTGRES_URL)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    repository = SqlWalletRepository(async_sessionmaker(engine, expire_on_commit=False))
    results = await asyncio.gather(*[
        repository.apply_entry("shop", "s", WalletEntryType.ORDER_AVAILABLE, 100,
                               idempotency_key=f"k{i % 10}", available_delta=100) for i in range(30)
    ])
    assert sum(result is not None for result in results) == 10  # 30 attempts, 10 distinct keys
    assert (await repository.get_by_shop("shop")).available_balance == 1_000
    assert len(await repository.list_entries("shop", limit=100)) == 10
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
    await engine.dispose()


def _client(service, subject="seller-1"):
    app = FastAPI()
    app.include_router(wallet_router)
    app.state.wallet_service = service
    app.dependency_overrides[current_actor] = lambda: Actor(subject, "user")
    return TestClient(app)


@pytest.mark.asyncio
async def test_routes_show_the_balances_and_the_ledger():
    shop, _wallets, service, orders, delivery = await _world(hold_hours=0)
    await _deliver(orders, delivery, _order(shop_id=shop.id))
    client = _client(service)
    body = client.get(f"/v1/seller/shops/{shop.id}/wallet").json()
    assert body == {"shop_id": shop.id, "currency": "XOF", "pending_minor": 0, "available_minor": 9_000,
                    "reserved_minor": 0, "debt_minor": 0, "beneficiary_configured": False, "beneficiary": None}
    items = client.get(f"/v1/seller/shops/{shop.id}/wallet/entries").json()["items"]
    assert items[0]["type"] == "order_available" and items[0]["available_delta_minor"] == 9_000
    assert items[0]["details"]["commission_minor"] == 1_000
    assert client.get(f"/v1/seller/shops/{shop.id}/wallet/entries?limit=0").status_code == 422


@pytest.mark.asyncio
async def test_routes_refuse_another_sellers_wallet():
    shop, _wallets, service, _orders, _delivery = await _world()
    # the real app maps DiddiShopError to its error body; here the raw exception proves the guard
    with pytest.raises(ConflictError):
        _client(service, "intruder").get(f"/v1/seller/shops/{shop.id}/wallet")


def test_the_migration_creates_the_wallet_tables(tmp_path, monkeypatch):
    from alembic.config import Config

    from alembic import command

    url = f"sqlite+aiosqlite:///{(tmp_path / 'w.db').as_posix()}"
    monkeypatch.setenv("DIDDI_SHOP_DATABASE_URL", url)
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    engine = sa.create_engine(url.replace("+aiosqlite", ""))
    try:
        inspector = sa.inspect(engine)
        assert {"seller_wallets", "seller_wallet_entries"} <= set(inspector.get_table_names())
        assert {"idempotency_key", "available_delta"} <= {c["name"] for c in inspector.get_columns("seller_wallet_entries")}
    finally:
        engine.dispose()
    command.downgrade(config, "0002_business_aggregates")
