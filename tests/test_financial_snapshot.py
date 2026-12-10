"""Seller wallet W1: the financial snapshot frozen at order creation and its use by Rewards."""
import pytest
from pydantic import ValidationError

from app_base.core.errors import ConflictError
from app_base.core.settings import Settings
from app_base.modules.cart.domain.entities import CartLine
from app_base.modules.cart.infra.repositories import InMemoryCartRepository
from app_base.modules.catalog.domain.entities import Product, ProductStatus
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.checkout.application.checkout_service import CheckoutApplicationService
from app_base.modules.checkout.infra.repositories import InMemoryCheckoutRepository
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order
from app_base.modules.orders.domain.financial import (
    build_financial_snapshot,
    require_snapshot,
    seller_net_minor,
    snapshot_of,
)
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from app_base.modules.rewards.application.use_cases import RewardsService
from app_base.shared_kernel.contracts.rewards import RewardQuote, RewardReservation
from tests.test_checkout import Payment, Quote


def _snapshot(items=10_000, delivery=500, discount=0, bps=1000):
    return build_financial_snapshot(
        items_total_minor=items, delivery_fee_minor=delivery, discount_minor=discount, commission_bps=bps
    )


def test_commission_is_taken_on_the_items_only_and_the_delivery_goes_elsewhere():
    snapshot = _snapshot(items=10_000, delivery=2_000)
    assert snapshot.commission_minor == 1_000 and snapshot.seller_net_minor == 9_000
    assert snapshot.delivery_fee_minor == 2_000


def test_a_rewards_discount_is_not_deducted_from_the_seller():
    assert _snapshot(discount=0).seller_net_minor == _snapshot(discount=3_000).seller_net_minor == 9_000


@pytest.mark.parametrize("items,bps,commission,net", [
    (1_005, 1000, 101, 904),   # 100.5 -> rounded up: the seller's share is rounded down
    (999, 333, 34, 965),       # 33.27 -> 34
    (1_000, 0, 0, 1_000),
    (1_000, 10_000, 1_000, 0),
    (0, 1000, 0, 0),
])
def test_commission_is_rounded_up_to_a_whole_franc(items, bps, commission, net):
    snapshot = _snapshot(items=items, bps=bps)
    assert (snapshot.commission_minor, snapshot.seller_net_minor) == (commission, net)
    assert snapshot.commission_minor + snapshot.seller_net_minor == items


@pytest.mark.parametrize("bps", [-1, 10_001])
def test_a_commission_outside_zero_to_ten_thousand_is_refused(bps):
    with pytest.raises(ValueError):
        _snapshot(bps=bps)


def test_negative_amounts_are_refused():
    with pytest.raises(ValueError):
        _snapshot(items=-1)


def test_the_hash_is_stable_and_follows_every_figure():
    assert _snapshot().sha256 == _snapshot().sha256
    assert len({_snapshot().sha256, _snapshot(items=10_001).sha256, _snapshot(bps=900).sha256,
                _snapshot(delivery=0).sha256, _snapshot(discount=1).sha256}) == 5


def test_the_snapshot_survives_a_round_trip_through_the_order_json():
    snapshot = _snapshot(discount=100)
    order = Order("o1", "s1", "c1", 100, metadata={"financial": snapshot.to_dict()})
    assert snapshot_of(order) == snapshot
    assert require_snapshot(order) == snapshot


def test_an_order_without_snapshot_keeps_its_old_behaviour():
    legacy = Order("o1", "s1", "c1", 7_000)
    assert snapshot_of(legacy) is None and seller_net_minor(legacy) == 7_000
    assert seller_net_minor(Order("o2", "s1", "c1", 7_000, metadata={"net_seller_minor": 6_000})) == 6_000
    with pytest.raises(ConflictError):
        require_snapshot(legacy)


def test_the_commission_setting_is_bounded_and_defaults_to_ten_percent():
    assert Settings().seller_commission_bps == 1000
    with pytest.raises(ValidationError):
        Settings(seller_commission_bps=10_001)


class Adapter:
    def __init__(self):
        self.confirmed = None

    async def quote(self, _payload):
        return RewardQuote(eligible=True, entitlement_id="ent-1", campaign_version_id="v1",
                           discount_minor=100, final_amount_minor=1400, currency="XOF")

    async def reserve(self, payload, idempotency_key):
        return RewardReservation(reservation_id="res-1", entitlement_id=payload["entitlement_id"],
                                 operation_id=idempotency_key, reserved_amount_minor=100)

    async def confirm(self, payload, idempotency_key):
        self.confirmed = payload
        return {"consumption_id": "cons-1"}


async def _create(commission_bps=None, rewards=None, campaign=False):
    products = InMemoryProductRepository()
    await products.save(Product("p1", "shop-1", "A", "", 1000, "XOF", 5, "x", [], ProductStatus.PUBLISHED))
    carts = InMemoryCartRepository()
    (await carts.get_or_create("buyer")).lines = [CartLine("p1", "shop-1", 1)]
    orders = InMemoryOrderRepository()
    extra = {} if commission_bps is None else {"seller_commission_bps": commission_bps}
    service = CheckoutApplicationService(
        carts, products, InMemoryCheckoutRepository(), orders, Quote(), Payment(), [], rewards=rewards, **extra
    )
    context = {"recipient_phone": "+2250700000000"}
    if campaign:
        context["rewards_campaign_id"] = "campaign-1"
    checkout = await service.create("buyer", "k1", context)
    return orders, checkout


@pytest.mark.asyncio
async def test_checkout_freezes_the_snapshot_on_each_order():
    orders, checkout = await _create()
    order = await orders.get(checkout.order_ids[0])
    snapshot = require_snapshot(order)
    assert (snapshot.items_total_minor, snapshot.delivery_fee_minor) == (1_000, 500)
    assert (snapshot.commission_bps, snapshot.commission_minor, snapshot.seller_net_minor) == (1000, 100, 900)
    assert order.total_minor == 1_500  # what the buyer pays is unchanged


@pytest.mark.asyncio
async def test_the_configured_commission_is_the_one_frozen():
    orders, checkout = await _create(commission_bps=250)
    snapshot = require_snapshot(await orders.get(checkout.order_ids[0]))
    assert (snapshot.commission_bps, snapshot.commission_minor, snapshot.seller_net_minor) == (250, 25, 975)


@pytest.mark.asyncio
async def test_a_discount_lowers_what_the_buyer_pays_not_what_the_seller_earns():
    orders, checkout = await _create(rewards=RewardsService(Adapter()), campaign=True)
    order = await orders.get(checkout.order_ids[0])
    snapshot = require_snapshot(order)
    assert order.total_minor == 1_400 and snapshot.discount_minor == 100
    assert snapshot.seller_net_minor == 900


@pytest.mark.asyncio
async def test_rewards_is_told_the_real_seller_share_when_the_payment_succeeds():
    adapter = Adapter()
    rewards = RewardsService(adapter)
    orders, checkout = await _create(rewards=rewards, campaign=True)
    order_id = checkout.order_ids[0]
    await OrderService(orders, [], rewards).apply_payment_event(order_id, "payment.succeeded", {"amount_minor": 1_400})
    assert adapter.confirmed["professional_payout_minor"] == 900
    assert adapter.confirmed["diddi_contribution_minor"] == 100
    assert adapter.confirmed["client_paid_minor"] == 1_400
    assert (await orders.get(order_id)).fulfillment_status == FulfillmentStatus.TO_CONFIRM
