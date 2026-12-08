"""Seller wallet W3: a refund takes back the seller share, the balance may go negative."""
import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.auth_deps import Actor, current_actor
from app_base.core.platform_models import Base
from app_base.core.settings import Settings
from app_base.modules.claims.domain.entities import ClaimDecision
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.domain.financial import build_financial_snapshot
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository
from app_base.modules.wallet.application.use_cases import SellerWalletService, earning_key
from app_base.modules.wallet.domain.entities import WalletEntryType
from app_base.modules.wallet.infra.repositories import InMemoryWalletRepository, SqlWalletRepository
from app_base.modules.wallet.presentation.router import admin_router


class Financial:
    def __init__(self):
        self.refunds = []

    async def refund(self, payment_id, amount, key):
        self.refunds.append((payment_id, amount, key))
        return {"refund_id": "r1", "status": "processing"}


def _order(shop_id, order_id="o1", items=10_000):
    snapshot = build_financial_snapshot(items_total_minor=items, delivery_fee_minor=500, discount_minor=0,
                                        commission_bps=1000)
    return Order(order_id, shop_id, "c1", items + 500, fulfillment_status=FulfillmentStatus.DELIVERED,
                 payment_status=PaymentStatus.HELD, metadata={"financial": snapshot.to_dict()})


async def _world(hold_hours=0, credit=True):
    shops = InMemoryShopRepository()
    shop = await ShopService(shops).create("seller-1", "Shop", "Pickup", 3.8, 11.5)
    repository = InMemoryWalletRepository()
    wallet = SellerWalletService(repository, shops, funds_hold_hours=hold_hours)
    orders = InMemoryOrderRepository()
    order = _order(shop.id)
    await orders.create(order)
    if credit:
        await wallet.credit_delivered_order(order)
    financial = Financial()
    finance = FinanceService(OrderService(orders, []), InMemoryClaimRepository(), financial, wallet=wallet)
    return shop, repository, wallet, finance, financial, order


async def _balance(wallet, shop):
    current = await wallet.get_wallet(shop.id, "seller-1")
    return current.pending_balance, current.available_balance


@pytest.mark.asyncio
async def test_a_claim_won_by_the_buyer_takes_back_the_whole_seller_share():
    shop, repository, wallet, finance, financial, _ = await _world()
    claim = await finance.open_claim("o1", "c1", "broken")
    await finance.decide(claim.id, ClaimDecision.BUYER)
    assert financial.refunds[0][1] == 10_500
    assert await _balance(wallet, shop) == (0, 0)
    reversal = next(e for e in repository.entries if e.entry_type == WalletEntryType.ORDER_REVERSED)
    assert reversal.amount_minor == 9_000 and reversal.available_delta == -9_000
    assert reversal.metadata["refunded_minor"] == 10_500


@pytest.mark.asyncio
async def test_a_partial_refund_takes_back_the_share_pro_rata_rounded_up():
    shop, _repository, wallet, finance, _financial, _ = await _world()
    claim = await finance.open_claim("o1", "c1", "dent")
    await finance.decide(claim.id, ClaimDecision.PARTIAL, 5_250)
    assert await _balance(wallet, shop) == (0, 9_000 - 4_500)


@pytest.mark.asyncio
async def test_a_reversal_is_applied_once_per_refund_operation():
    shop, _repository, wallet, _finance, _financial, order = await _world()
    assert await wallet.reverse_for_refund(order, 10_500, "op-1") is not None
    assert await wallet.reverse_for_refund(order, 10_500, "op-1") is None
    assert await _balance(wallet, shop) == (0, 0)


@pytest.mark.asyncio
async def test_successive_refunds_never_take_back_more_than_the_order_earned():
    shop, _repository, wallet, _finance, _financial, order = await _world()
    await wallet.reverse_for_refund(order, 6_000, "op-1")   # 5 143
    await wallet.reverse_for_refund(order, 6_000, "op-2")   # would be 5 143: capped at what is left
    assert await _balance(wallet, shop) == (0, 0)
    assert await wallet.reverse_for_refund(order, 1_000, "op-3") is None


@pytest.mark.asyncio
async def test_if_the_seller_already_withdrew_the_balance_goes_negative():
    shop, repository, wallet, finance, _financial, _ = await _world()
    await repository.apply_entry(shop.id, "seller-1", WalletEntryType.ORDER_AVAILABLE, 9_000,
                                 idempotency_key="withdrawn", available_delta=-9_000)
    claim = await finance.open_claim("o1", "c1", "broken")
    await finance.decide(claim.id, ClaimDecision.BUYER)
    current = await wallet.get_wallet(shop.id, "seller-1")
    assert current.available_balance == -9_000
    assert await wallet.total_debt() == 9_000
    assert [w.shop_id for w in await wallet.list_wallets(negative_only=True)] == [shop.id]


@pytest.mark.asyncio
async def test_money_still_held_for_the_order_is_taken_before_the_available_balance():
    shop, _repository, wallet, _finance, _financial, order = await _world(hold_hours=48)
    assert await _balance(wallet, shop) == (9_000, 0)
    await wallet.reverse_for_refund(order, 3_000, "op-1")  # 2 572
    assert await _balance(wallet, shop) == (9_000 - 2_572, 0)
    await wallet.reverse_for_refund(order, 10_500, "op-2")  # the rest, 6 428
    assert await _balance(wallet, shop) == (0, 0)


@pytest.mark.asyncio
async def test_money_already_released_comes_from_the_available_balance():
    shop, repository, wallet, _finance, _financial, order = await _world(hold_hours=48)
    await repository.apply_entry(shop.id, "seller-1", WalletEntryType.ORDER_AVAILABLE, 9_000,
                                 idempotency_key="released", pending_delta=-9_000, available_delta=9_000,
                                 order_id=order.id)
    await wallet.reverse_for_refund(order, 10_500, "op-1")
    assert await _balance(wallet, shop) == (0, 0)


@pytest.mark.asyncio
async def test_an_order_never_credited_has_nothing_to_take_back():
    shop, repository, wallet, finance, financial, _ = await _world(credit=False)
    claim = await finance.open_claim("o1", "c1", "broken")
    await finance.decide(claim.id, ClaimDecision.BUYER)
    assert financial.refunds and repository.entries == []
    assert await _balance(wallet, shop) == (0, 0)


@pytest.mark.asyncio
async def test_a_claim_won_by_the_seller_takes_nothing_back():
    shop, _repository, wallet, finance, financial, _ = await _world()
    claim = await finance.open_claim("o1", "c1", "no reason")
    await finance.decide(claim.id, ClaimDecision.SELLER)
    assert financial.refunds == [] and await _balance(wallet, shop) == (0, 9_000)


def _client(wallet_service, actor_type="admin"):
    app = FastAPI()
    app.include_router(admin_router)
    app.state.wallet_service = wallet_service
    app.state.settings = Settings(environment="staging")
    app.dependency_overrides[current_actor] = lambda: Actor("operator-1", actor_type)
    return TestClient(app)


@pytest.mark.asyncio
async def test_admin_lists_indebted_shops_most_indebted_first_with_the_total_debt():
    shops = InMemoryShopRepository()
    repository = InMemoryWalletRepository()
    for shop_id, owner, balance in [("a", "o-a", -500), ("b", "o-b", 2_000), ("c", "o-c", -1_500)]:
        await repository.apply_entry(shop_id, owner, WalletEntryType.ORDER_AVAILABLE, abs(balance),
                                     idempotency_key=f"k-{shop_id}", available_delta=balance)
    service = SellerWalletService(repository, shops)
    client = _client(service)
    body = client.get("/v1/admin/shop/seller-wallets?negative=true").json()
    assert [(i["shop_id"], i["owner_id"], i["debt_minor"]) for i in body["items"]] == [("c", "o-c", 1_500), ("a", "o-a", 500)]
    assert body["total_debt_minor"] == 2_000
    everyone = client.get("/v1/admin/shop/seller-wallets").json()["items"]
    assert [i["shop_id"] for i in everyone] == ["c", "a", "b"]
    assert client.get("/v1/admin/shop/seller-wallets?limit=1&offset=1").json()["items"][0]["shop_id"] == "a"


@pytest.mark.asyncio
async def test_a_plain_user_cannot_list_every_wallet():
    service = SellerWalletService(InMemoryWalletRepository(), InMemoryShopRepository())
    assert _client(service, "user").get("/v1/admin/shop/seller-wallets").status_code == 403


@pytest_asyncio.fixture
async def sql_repository():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield SqlWalletRepository(async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


@pytest.mark.asyncio
async def test_sql_lists_debtors_first_and_sums_the_debt(sql_repository):
    for shop_id, balance in [("a", -500), ("b", 2_000), ("c", -1_500)]:
        await sql_repository.apply_entry(shop_id, "o", WalletEntryType.ORDER_AVAILABLE, abs(balance),
                                         idempotency_key=f"k-{shop_id}", available_delta=balance)
    assert [w.shop_id for w in await sql_repository.list_wallets(negative_only=True)] == ["c", "a"]
    assert [w.shop_id for w in await sql_repository.list_wallets()] == ["c", "a", "b"]
    assert await sql_repository.total_debt() == 2_000


@pytest.mark.asyncio
async def test_sql_reversal_through_the_service_keeps_the_ledger(sql_repository):
    shops = InMemoryShopRepository()
    shop = await ShopService(shops).create("seller-1", "Shop", "Pickup", 3.8, 11.5)
    service = SellerWalletService(sql_repository, shops)
    order = _order(shop.id)
    await service.credit_delivered_order(order)
    await service.reverse_for_refund(order, 10_500, "op-1")
    assert await service.reverse_for_refund(order, 10_500, "op-1") is None
    lines = await sql_repository.list_entries(shop.id, order_id="o1")
    assert sorted(line.entry_type.value for line in lines) == ["order_available", "order_reversed"]
    assert earning_key("o1") in {line.idempotency_key for line in lines}
    assert (await sql_repository.get_by_shop(shop.id)).available_balance == 0
