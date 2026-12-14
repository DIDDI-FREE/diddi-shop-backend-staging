"""Facts reported to DiddiRewards: what is reported, when, and that none is ever lost."""
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.platform_models import Base
from app_base.integrations.diddirewards import DiddiRewardsAdapter
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from app_base.modules.rewards.application.facts import RewardFactReporter, RewardFactSender
from app_base.modules.rewards.application.ports import RewardsServiceError
from app_base.modules.rewards.infra.facts_store import InMemoryRewardFactStore, SqlRewardFactStore
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository


async def _setup(*, status=FulfillmentStatus.IN_TRANSIT, payment=PaymentStatus.HELD, discount=0, reserved=False):
    shops = InMemoryShopRepository()
    shop = await ShopService(shops).create("seller-1", "Shop", "Pickup", 3.8, 11.5)
    store = InMemoryRewardFactStore()
    orders = InMemoryOrderRepository()
    metadata = {"delivery_request": {"customer_user_id": "buyer-1"}, "rewards_discount_minor": discount}
    if reserved:
        metadata["rewards"] = {"reservation_id": "res-1"}
    order = Order("o1", shop.id, "c1", 5000 - discount, fulfillment_status=status,
                  payment_status=payment, metadata=metadata)
    await orders.create(order)
    service = OrderService(orders, [], None, RewardFactReporter(store, shops))
    return service, store, order


def _payloads(store):
    return {fact_id: record.payload for fact_id, record in store.records.items()}


@pytest.mark.asyncio
async def test_a_delivered_order_is_reported_paid_with_the_amount_before_discount():
    service, store, _order = await _setup(discount=500, reserved=True)
    await service.transition("o1", FulfillmentStatus.DELIVERED, "delivery.delivered", "diddisend")
    fact = _payloads(store)["diddishop:order.paid:o1"]
    assert fact["schema_version"] == "1" and fact["type"] == "order.paid"
    assert fact["customer_id"] == "buyer-1" and fact["professional_id"] == "seller-1"
    assert fact["amount_minor"] == 5000 and fact["discount_minor"] == 500
    assert fact["payment_method"] == "online" and fact["parent"] is None
    assert fact["rewards_reservation_id"] == "res-1"
    assert fact["currency"] == "XOF" and fact["order_id"] == "o1"


@pytest.mark.asyncio
async def test_nothing_is_reported_before_the_order_is_delivered():
    service, store, _ = await _setup(status=FulfillmentStatus.TO_CONFIRM)
    await service.transition("o1", FulfillmentStatus.TO_PREPARE, "seller_confirmed", "seller")
    assert store.records == {}


@pytest.mark.asyncio
async def test_a_replayed_delivery_is_queued_once():
    service, store, _order = await _setup()
    await service.transition("o1", FulfillmentStatus.DELIVERED, "delivery.delivered", "diddisend")
    fresh = await service.get("o1")
    fresh.fulfillment_status = FulfillmentStatus.IN_TRANSIT  # the webhook is delivered again
    fresh.metadata.pop("rewards_fact_paid")
    await service.repository.save(fresh)
    await service.transition("o1", FulfillmentStatus.DELIVERED, "delivery.delivered", "diddisend")
    assert len(store.records) == 1


@pytest.mark.asyncio
async def test_an_order_cancelled_before_payment_is_reported_cancelled():
    service, store, _ = await _setup(status=FulfillmentStatus.PAYMENT_PENDING, payment=PaymentStatus.PENDING)
    await service.apply_payment_event("o1", "payment.cancelled", {})
    assert _payloads(store)["diddishop:order.cancelled:o1"]["type"] == "order.cancelled"


@pytest.mark.asyncio
async def test_a_paid_order_cancelled_by_the_seller_is_not_reported_cancelled():
    service, store, _ = await _setup(status=FulfillmentStatus.TO_CONFIRM)
    await service.transition("o1", FulfillmentStatus.CANCELLED, "seller_refused", "seller")
    assert store.records == {}


@pytest.mark.asyncio
async def test_a_full_refund_of_a_reported_order_is_reported():
    service, store, _ = await _setup()
    await service.transition("o1", FulfillmentStatus.DELIVERED, "delivery.delivered", "diddisend")
    await service.apply_payment_event("o1", "payment.refunded", {"amount_minor": 5000, "refund_id": "r1"})
    fact = _payloads(store)["diddishop:order.refunded:o1"]
    assert fact["full"] is True and fact["refunded_amount_minor"] == 5000


@pytest.mark.asyncio
async def test_a_partial_refund_has_its_own_fact_id():
    service, store, _ = await _setup()
    await service.transition("o1", FulfillmentStatus.DELIVERED, "delivery.delivered", "diddisend")
    await service.apply_payment_event("o1", "payment.refunded", {"amount_minor": 1000, "partial": True, "refund_id": "r1"})
    fact = _payloads(store)["diddishop:order.refunded:o1:r1"]
    assert fact["full"] is False and fact["refunded_amount_minor"] == 1000


@pytest.mark.asyncio
async def test_a_refund_of_an_order_never_reported_paid_is_not_reported():
    service, store, _ = await _setup(status=FulfillmentStatus.TO_CONFIRM)
    await service.apply_payment_event("o1", "payment.refunded", {"amount_minor": 5000})
    assert store.records == {}


@pytest.mark.asyncio
async def test_an_order_without_a_customer_is_skipped_not_invented():
    service, store, order = await _setup()
    order.metadata["delivery_request"] = {}
    await service.repository.save(order)
    await service.transition("o1", FulfillmentStatus.DELIVERED, "delivery.delivered", "diddisend")
    assert store.records == {}


class Rewards:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    async def report_fact(self, fact, fact_id):
        self.calls.append(fact_id)
        outcome = self.outcomes.pop(0) if self.outcomes else {"status": "accepted", "actions": []}
        if isinstance(outcome, int):
            raise RewardsServiceError(outcome)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


async def _queued():
    service, store, _ = await _setup()
    await service.transition("o1", FulfillmentStatus.DELIVERED, "delivery.delivered", "diddisend")
    return store


@pytest.mark.asyncio
async def test_an_accepted_fact_is_delivered_and_not_sent_again():
    store = await _queued()
    rewards = Rewards()
    sender = RewardFactSender(store, rewards)
    assert await sender.run_once() == 1
    assert await sender.run_once() == 0
    assert rewards.calls == ["diddishop:order.paid:o1"]
    assert store.records["diddishop:order.paid:o1"].status == "delivered"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [503, 401, 403, 429, httpx.ConnectTimeout("slow")])
async def test_rewards_down_or_missing_scope_keeps_the_fact_for_a_later_retry(failure):
    store = await _queued()
    sender = RewardFactSender(store, Rewards(failure))
    assert await sender.run_once() == 0
    record = store.records["diddishop:order.paid:o1"]
    assert record.status == "pending" and record.attempts == 1 and record.last_error
    assert record.available_at > datetime.now(UTC)
    assert await sender.run_once() == 0  # not due yet: not hammered


@pytest.mark.asyncio
async def test_a_fact_that_becomes_due_again_is_resent_unchanged():
    store = await _queued()
    rewards = Rewards(503)
    sender = RewardFactSender(store, rewards)
    await sender.run_once()
    store.records["diddishop:order.paid:o1"].available_at = datetime.now(UTC) - timedelta(seconds=1)
    assert await sender.run_once() == 1
    assert rewards.calls == ["diddishop:order.paid:o1"] * 2


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 404, 409, 422])
async def test_a_refused_fact_is_marked_failed_and_never_resent(status):
    store = await _queued()
    rewards = Rewards(status)
    sender = RewardFactSender(store, rewards)
    assert await sender.run_once() == 0
    assert store.records["diddishop:order.paid:o1"].status == "failed"
    assert await sender.run_once() == 0
    assert len(rewards.calls) == 1


@pytest.mark.asyncio
async def test_delivered_facts_are_purged_after_the_retention_and_pending_ones_are_kept():
    store = await _queued()
    sender = RewardFactSender(store, Rewards(), retention_days=14)
    await sender.run_once()
    store.records["diddishop:order.paid:o1"].delivered_at = datetime.now(UTC) - timedelta(days=15)
    store.records["diddishop:order.cancelled:x"] = store.records["diddishop:order.paid:o1"].__class__(
        "diddishop:order.cancelled:x", {}, status="pending")
    await sender.run_once()
    assert "diddishop:order.paid:o1" not in store.records
    assert "diddishop:order.cancelled:x" in store.records


@pytest.mark.asyncio
async def test_a_credit_action_is_never_confirmed_while_shop_has_no_wallet(caplog):
    store = await _queued()
    action = {"action_id": "a1", "type": "credit_professional", "amount_minor": 1000}
    sender = RewardFactSender(store, Rewards({"status": "accepted", "actions": [action]}))
    with caplog.at_level("WARNING", logger="diddi_shop.rewards_facts"):
        await sender.run_once()
    assert any("rewards.action.not_handled" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_the_adapter_posts_the_fact_with_its_id_as_idempotency_key():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["key"], seen["body"] = str(request.url), request.headers["Idempotency-Key"], request.content
        return httpx.Response(200, json={"fact_id": "f1", "status": "accepted", "actions": []})

    adapter = DiddiRewardsAdapter(base_url="https://rewards.example", audience="diddirewards",
                                  transport=httpx.MockTransport(handler))
    answer = await adapter.report_fact({"type": "order.paid"}, "diddishop:order.paid:o1")
    assert seen["url"] == "https://rewards.example/internal/v1/rewards/integrations/diddishop/facts"
    assert seen["key"] == "diddishop:order.paid:o1"
    assert answer["status"] == "accepted"


@pytest.mark.asyncio
async def test_the_sql_store_queues_once_retries_and_purges():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    store = SqlRewardFactStore(async_sessionmaker(engine, expire_on_commit=False))
    from app_base.modules.rewards.domain.facts import RewardFactRecord

    assert await store.add(RewardFactRecord("f1", {"a": 1})) is True
    assert await store.add(RewardFactRecord("f1", {"a": 1})) is False
    assert [r.fact_id for r in await store.pending()] == ["f1"]
    await store.mark_retry("f1", "HTTP 503", 1, datetime.now(UTC) + timedelta(minutes=5))
    assert await store.pending() == []
    await store.mark_retry("f1", "HTTP 503", 2, datetime.now(UTC) - timedelta(seconds=1))
    assert (await store.pending())[0].attempts == 2
    await store.mark_delivered("f1")
    assert await store.pending() == []
    assert await store.purge_delivered(datetime.now(UTC) + timedelta(days=1)) == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_the_stored_reason_names_the_cause_not_only_the_class():
    store = await _queued()
    try:
        try:
            raise httpx.HTTPStatusError(
                "401 for url https://id.example/auth?secret=hidden",
                request=httpx.Request("POST", "https://id.example/auth"),
                response=httpx.Response(401),
            )
        except httpx.HTTPError as inner:
            raise RuntimeError("Unable to acquire DiddiFreeID token for diddirewards") from inner
    except RuntimeError as failure:
        error = failure
    await RewardFactSender(store, Rewards(error)).run_once()
    reason = store.records["diddishop:order.paid:o1"].last_error
    assert reason == "RuntimeError: Unable to acquire DiddiFreeID token for diddirewards <- HTTPStatusError 401"
    assert "secret" not in reason and "https" not in reason
