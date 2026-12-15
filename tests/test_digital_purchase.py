"""Digital products, lot 2: buying a PDF, paid then delivered at once, with the buyer's access granted once."""

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.api_contracts import order_response
from app_base.core.business_models import OrderRecord
from app_base.core.business_repositories import SqlOrderRepository
from app_base.core.errors import ConflictError, InvalidTransitionError, ValidationError
from app_base.core.library_models import EntitlementRecord
from app_base.modules.cart.application.use_cases import CartService
from app_base.modules.cart.domain.entities import CartLine
from app_base.modules.cart.infra.repositories import InMemoryCartRepository
from app_base.modules.catalog.domain.entities import Product, ProductKind, ProductStatus
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.checkout.application.checkout_service import CheckoutApplicationService
from app_base.modules.checkout.infra.repositories import InMemoryCheckoutRepository
from app_base.modules.library.application.fulfilment import DigitalFulfilment
from app_base.modules.library.infra.repositories import InMemoryEntitlementRepository, SqlEntitlementRepository
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, OrderKind, PaymentStatus
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from app_base.modules.rewards.application.facts import RewardFactReporter
from app_base.modules.rewards.infra.facts_store import InMemoryRewardFactStore
from app_base.modules.shops.domain.entities import Shop
from app_base.modules.shops.infra.repositories import InMemoryShopRepository
from tests.test_checkout import Payment

PHONE = {"recipient_phone": "+2250700000000"}


class Quote:
    def __init__(self):
        self.shops = []

    async def quote(self, shop_id, cart_lines, delivery_context=None):
        self.shops.append(shop_id)
        return 500


class Wallet:
    def __init__(self):
        self.credited = []

    async def credit_delivered_order(self, order):
        self.credited.append(order.id)


class World:
    pass


async def _world() -> World:
    w = World()
    w.products = InMemoryProductRepository()
    await w.products.save(Product("cup", "shop-1", "Cup", "", 1000, "XOF", 5, "home", [], ProductStatus.PUBLISHED))
    await w.products.save(Product(
        "guide", "shop-1", "Guide", "", 2000, "XOF", 0, "books", [], ProductStatus.PUBLISHED,
        kind=ProductKind.DIGITAL, document_file_id="secret-file", document_pages=12, document_sha256="ab" * 32,
    ))
    w.carts, w.orders = InMemoryCartRepository(), InMemoryOrderRepository()
    w.library, w.wallet, w.quote = InMemoryEntitlementRepository(), Wallet(), Quote()
    shops = InMemoryShopRepository()
    await shops.save(Shop("shop-1", "seller-1", "Shop", "Douala", 4.0, 9.7))
    w.fulfilment = DigitalFulfilment(w.orders, w.library, w.wallet)
    w.facts_store = InMemoryRewardFactStore()
    w.order_service = OrderService(
        w.orders, [], None, RewardFactReporter(w.facts_store, shops), digital_delivery=w.fulfilment
    )
    w.checkout = CheckoutApplicationService(
        w.carts, w.products, InMemoryCheckoutRepository(), w.orders, w.quote, Payment(), [],
        shops=shops, library=w.library,
    )
    w.cart_service = CartService(w.carts, w.products, w.library)
    return w


async def _buy(w, lines):
    cart = await w.carts.get_or_create("buyer")
    cart.lines = lines
    return await w.checkout.create("buyer", f"key-{len(w.orders._orders)}", {**PHONE, "recipient_name": "A",
                                   "dropoff_location": {"lat": 4.0, "lng": 9.7, "address": "Rue"}})


async def _pay(w, order_id):
    return await w.order_service.apply_payment_event(order_id, "payment.succeeded", {})


@pytest.mark.asyncio
async def test_a_mixed_cart_makes_one_order_per_kind_and_only_the_physical_one_is_delivered_and_stocked():
    w = await _world()
    checkout = await _buy(w, [CartLine("cup", "shop-1", 2), CartLine("guide", "shop-1", 1)])
    orders = {o.kind: o for o in [await w.orders.get(i) for i in checkout.order_ids]}
    assert set(orders) == {OrderKind.PHYSICAL, OrderKind.DIGITAL}
    assert w.quote.shops == ["shop-1"]  # the guide was not quoted
    assert orders[OrderKind.DIGITAL].total_minor == 2000
    assert orders[OrderKind.PHYSICAL].total_minor == 2000 + 500
    assert w.products.items["cup"].stock == 3 and w.products.items["guide"].stock == 0
    body = order_response(orders[OrderKind.DIGITAL])
    assert body["kind"] == "digital" and "secret-file" not in str(body)


@pytest.mark.asyncio
async def test_a_cart_of_only_a_guide_needs_no_address_and_no_delivery_quote():
    w = await _world()
    cart = await w.carts.get_or_create("buyer")
    cart.lines = [CartLine("guide", "shop-1", 1)]
    await w.checkout.require_delivery_details("buyer", {})
    checkout = await w.checkout.create("buyer", "k1", PHONE)
    assert checkout.delivery_fee_minor == 0 and w.quote.shops == []
    cart.lines = [CartLine("cup", "shop-1", 1)]
    with pytest.raises(ValidationError):
        await w.checkout.require_delivery_details("buyer", {})


@pytest.mark.asyncio
async def test_payment_delivers_a_digital_order_at_once_and_grants_access_once():
    w = await _world()
    checkout = await _buy(w, [CartLine("guide", "shop-1", 1)])
    order_id = checkout.order_ids[0]

    delivered = await _pay(w, order_id)
    await _pay(w, order_id)  # the callback arrives twice

    assert delivered.fulfillment_status == FulfillmentStatus.DELIVERED
    assert delivered.payment_status == PaymentStatus.HELD and "delivered_at" in delivered.metadata
    assert w.wallet.credited == [order_id]
    [entitlement] = await w.library.list_for_buyer("buyer")
    assert (entitlement.product_id, entitlement.document_file_id, entitlement.document_pages) == ("guide", "secret-file", 12)
    assert "diddishop:order.paid:" + order_id in w.facts_store.records  # Rewards hears about the sale


@pytest.mark.asyncio
async def test_a_guide_bought_cannot_be_bought_again_or_put_in_the_cart():
    w = await _world()
    checkout = await _buy(w, [CartLine("guide", "shop-1", 1)])
    await _pay(w, checkout.order_ids[0])
    with pytest.raises(ConflictError):
        await w.cart_service.add("buyer", "guide", 1)
    cart = await w.carts.get_or_create("buyer")
    cart.lines = [CartLine("guide", "shop-1", 1)]
    with pytest.raises(ConflictError):
        await w.checkout.create("buyer", "k2", PHONE)


@pytest.mark.asyncio
async def test_a_digital_line_counts_once_whatever_the_quantity_asked():
    w = await _world()
    cart = await w.cart_service.add("buyer", "guide", 3)
    assert [(line.product_id, line.quantity) for line in cart.lines] == [("guide", 1)]
    again = await w.cart_service.add("buyer", "guide", 1)
    assert len(again.lines) == 1
    with pytest.raises(ConflictError):
        await w.cart_service.set_quantity("buyer", "guide", 2)


def test_only_a_digital_order_skips_the_seller_confirmation_and_the_shipping():
    physical = Order("o1", "s", "c", 100)
    with pytest.raises(InvalidTransitionError):
        physical.transition(FulfillmentStatus.DELIVERED, reason="x", actor="x")
    digital = Order("o2", "s", "c", 100, kind=OrderKind.DIGITAL)
    with pytest.raises(InvalidTransitionError):
        digital.transition(FulfillmentStatus.TO_CONFIRM, reason="x", actor="x")
    digital.transition(FulfillmentStatus.DELIVERED, reason="payment", actor="diddipay")


@pytest.mark.asyncio
async def test_a_digital_order_that_is_never_paid_gives_no_stock_back():
    w = await _world()
    checkout = await _buy(w, [CartLine("guide", "shop-1", 1)])
    await w.order_service.apply_payment_event(checkout.order_ids[0], "payment.failed", {})
    await w.checkout.apply_payment_event(checkout.id, "payment.failed", {})
    assert w.products.items["guide"].stock == 0


@pytest_asyncio.fixture
async def sql():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(OrderRecord.__table__.create)
        await connection.run_sync(EntitlementRecord.__table__.create)
    factory = async_sessionmaker(engine)
    yield SqlOrderRepository(factory), SqlEntitlementRepository(factory)
    await engine.dispose()


@pytest.mark.asyncio
async def test_the_sweep_gives_access_to_an_order_delivered_just_before_a_crash(sql):
    orders, entitlements = sql
    delivered = Order("o1", "s1", "c1", 2000, kind=OrderKind.DIGITAL, fulfillment_status=FulfillmentStatus.DELIVERED,
                      payment_status=PaymentStatus.HELD)
    delivered.metadata = {
        "delivery_request": {"customer_user_id": "buyer"},
        "digital_documents": {"guide": {"file_id": "f1", "pages": 3, "sha256": "cd" * 32}},
    }
    shipped = Order("o2", "s1", "c1", 500, fulfillment_status=FulfillmentStatus.DELIVERED)
    await orders.create(delivered)
    await orders.create(shipped)
    wallet = Wallet()
    fulfilment = DigitalFulfilment(orders, entitlements, wallet)

    assert await fulfilment.repair() == 1
    assert await fulfilment.repair() == 0  # nothing left to repair

    assert wallet.credited == ["o1"]
    assert await entitlements.owns("buyer", "guide")
    assert not await entitlements.owns("someone-else", "guide")
