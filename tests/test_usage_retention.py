"""E2: raw events are deleted after 90 days; what they add up to, per product and per day, stays."""

from datetime import UTC, date, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.analytics_models import ProductDayTotalsRecord, UsageEventRecord
from app_base.core.platform_models import Base
from app_base.modules.analytics.application.retention import UsageRetentionService
from app_base.modules.analytics.application.server_events import OrderEventRecorder
from app_base.modules.analytics.application.collector import EventCollector
from app_base.modules.analytics.domain.entities import ORDER_PLACED, UsageEvent
from app_base.modules.analytics.infra.repositories import InMemoryUsageEventRepository, SqlUsageEventRepository
from app_base.modules.cart.domain.entities import CartLine
from app_base.modules.cart.infra.repositories import InMemoryCartRepository
from app_base.modules.catalog.domain.entities import Product, ProductStatus
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.checkout.application.checkout_service import CheckoutApplicationService
from app_base.modules.checkout.infra.repositories import InMemoryCheckoutRepository
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from tests.test_checkout import Payment, Quote

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _event(n, type_, when, product="p1", received=None, quantity=None, shop="s1", user=None, anon="anon-1234"):
    return UsageEvent(
        event_id=f"evt-{n:08d}", type=type_, occurred_at=when, received_at=received or when, anonymous_id=anon,
        user_id=user, session_id=None, platform="web", product_id=product, shop_id=shop, quantity=quantity)


@pytest_asyncio.fixture
async def sql_repo():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine)
    yield SqlUsageEventRepository(factory), factory
    await engine.dispose()


async def _scenario(repo):
    yesterday = NOW - timedelta(days=1)
    await repo.add_many([
        _event(1, "product_impression", yesterday), _event(2, "product_impression", yesterday),
        _event(3, "product_click", yesterday), _event(4, "product_view", yesterday),
        _event(5, "cart_add", yesterday), _event(6, "checkout_start", yesterday),
        _event(7, ORDER_PLACED, yesterday, quantity=3),
        _event(8, "cart_remove", yesterday),  # not counted
        _event(9, "product_view", yesterday, product="p2", shop="s2"),
        _event(10, "product_view", NOW),  # today
    ])


@pytest.mark.asyncio
async def test_a_day_is_counted_per_product_and_counting_again_gives_the_same_result(sql_repo):
    repo, factory = sql_repo
    await _scenario(repo)
    service = UsageRetentionService(repo, 90)
    await service.run_once(NOW)
    await service.run_once(NOW)
    async with factory() as session:
        rows = {(r.day, r.product_id): r for r in (await session.execute(select(ProductDayTotalsRecord))).scalars()}
    p1 = rows[(date(2026, 12, 14), "p1")]
    assert (p1.impressions, p1.clicks, p1.views, p1.cart_adds, p1.checkout_starts) == (2, 1, 1, 1, 1)
    assert (p1.orders_placed, p1.units_ordered, p1.shop_id) == (1, 3, "s1")
    assert rows[(date(2026, 12, 14), "p2")].views == 1 and rows[(date(2026, 12, 15), "p1")].views == 1
    assert len(rows) == 3


@pytest.mark.asyncio
async def test_an_event_older_than_the_retention_disappears_and_its_day_stays(sql_repo):
    repo, factory = sql_repo
    old_day = NOW - timedelta(days=89)
    await repo.add_many([_event(1, "product_view", old_day), _event(2, "product_view", old_day, product="p2")])
    service = UsageRetentionService(repo, 90)
    await service.run_once(old_day + timedelta(hours=1))  # counted while it is recent
    assert await service.run_once(NOW) == 0  # 89 days: kept
    assert await service.run_once(NOW + timedelta(days=2)) == 2  # 91 days: gone
    async with factory() as session:
        assert (await session.execute(select(func.count()).select_from(UsageEventRecord))).scalar() == 0
        views = (await session.execute(select(func.sum(ProductDayTotalsRecord.views)))).scalar()
    assert views == 2  # the totals of that day are still there


@pytest.mark.asyncio
async def test_a_day_that_is_not_counted_any_more_is_never_rewritten():
    repo = InMemoryUsageEventRepository()
    await _scenario(repo)
    old = NOW - timedelta(days=30)
    repo.totals[old.date()] = []  # a closed day
    await UsageRetentionService(repo, 90).run_once(NOW)
    assert old.date() in repo.totals and repo.totals[old.date()] == []


@pytest.mark.asyncio
async def test_the_in_memory_counting_matches_the_sql_counting(sql_repo):
    sql, _ = sql_repo
    memory = InMemoryUsageEventRepository()
    await _scenario(sql)
    await _scenario(memory)
    start = NOW.replace(hour=0) - timedelta(days=1)
    key = lambda t: t.product_id  # noqa: E731
    args = (start, start + timedelta(days=1), NOW, timedelta(hours=24))
    assert sorted(await sql.day_totals(*args), key=key) == sorted(await memory.day_totals(*args), key=key)


@pytest.mark.asyncio
async def test_a_checkout_leaves_one_order_event_per_product_and_a_failure_never_blocks_the_sale():
    products = InMemoryProductRepository()
    await products.save(Product("p1", "shop-1", "A", "", 1000, "XOF", 5, "x", [], ProductStatus.PUBLISHED))
    carts = InMemoryCartRepository()
    cart = await carts.get_or_create("buyer")
    cart.lines = [CartLine("p1", "shop-1", 2)]
    events = InMemoryUsageEventRepository()
    service = CheckoutApplicationService(
        carts, products, InMemoryCheckoutRepository(), InMemoryOrderRepository(), Quote(), Payment(), [],
        order_events=OrderEventRecorder(events))
    checkout = await service.create("buyer", "shop:checkout:1", {"recipient_phone": "+2250700000000"})
    (stored,) = events.events.values()
    assert (stored.type, stored.product_id, stored.quantity, stored.user_id, stored.source) == \
        (ORDER_PLACED, "p1", 2, "buyer", "server")
    assert stored.event_id.startswith("o-" + checkout.order_ids[0]) and len(stored.event_id) <= 64

    class Broken:
        async def add_many(self, _):
            raise RuntimeError("database down")

    await OrderEventRecorder(Broken()).order_placed("buyer", "shop-1", "o1", [{"product_id": "p1", "quantity": 1}])


DAY = NOW.replace(hour=0) - timedelta(days=2)  # two days ago: every wait of 24 h is over
WAIT = timedelta(hours=24)


async def _abandoned(repo, now=NOW):
    totals = await repo.day_totals(DAY, DAY + timedelta(days=1), now, WAIT)
    return {t.product_id: t.abandoned_carts for t in totals}


@pytest_asyncio.fixture(params=["memory", "sql"])
async def either_repo(request, sql_repo):
    yield InMemoryUsageEventRepository() if request.param == "memory" else sql_repo[0]


@pytest.mark.asyncio
async def test_a_product_added_and_not_ordered_is_an_abandoned_cart(either_repo):
    repo = either_repo
    at = DAY + timedelta(hours=10)
    await repo.add_many([
        _event(1, "cart_add", at, user="u1"),  # never ordered
        _event(2, "cart_add", at, user="u2"), _event(3, ORDER_PLACED, at + timedelta(hours=2), user="u2", quantity=1),
        _event(4, "cart_add", at, user="u3"),
        _event(5, ORDER_PLACED, at + timedelta(hours=30), user="u3", quantity=1),  # too late: the cart was abandoned
        _event(6, "cart_add", at, product="p2", user="u1", shop="s2"),
        _event(7, "cart_add", at + timedelta(hours=1), product="p2", user="u1", shop="s2"),  # the same buyer, again
    ])
    assert await _abandoned(repo) == {"p1": 2, "p2": 1}


@pytest.mark.asyncio
async def test_an_add_is_judged_only_when_the_waiting_time_is_over(either_repo):
    repo = either_repo
    at = NOW - timedelta(hours=5)
    await repo.add_many([_event(1, "cart_add", at, user="u1")])
    today = NOW.replace(hour=0)
    totals = await repo.day_totals(today, today + timedelta(days=1), NOW, WAIT)
    assert [t.abandoned_carts for t in totals] == [0]  # 5 h later it is too early to say
    later = await repo.day_totals(today, today + timedelta(days=1), NOW + timedelta(hours=20), WAIT)
    assert [t.abandoned_carts for t in later] == [1]  # 25 h after the add, nothing was ordered


@pytest.mark.asyncio
async def test_what_a_visitor_did_before_logging_in_joins_the_account_and_a_later_order_cancels_the_abandon(either_repo):
    repo = either_repo
    at = DAY + timedelta(hours=10)
    await repo.add_many([_event(1, "cart_add", at, anon="visitor-device-1")])  # no account yet
    assert await _abandoned(repo) == {"p1": 1}
    # the visitor logs in: the app sends a batch with the same device id and the account in the token
    collector = EventCollector(repo)
    batch = {"anonymous_id": "visitor-device-1", "context": {"platform": "web"}}
    await collector.collect(batch, [{"event_id": "evt-login-0001", "type": "product_view", "occurred_at": NOW,
                                     "product_id": "p9"}], user_id="u1", now=NOW)
    await repo.add_many([_event(2, ORDER_PLACED, at + timedelta(hours=1), user="u1", quantity=1)])
    assert await _abandoned(repo) == {"p1": 0}


@pytest.mark.asyncio
async def test_linking_a_device_never_takes_over_events_that_already_have_an_account(either_repo):
    repo = either_repo
    await repo.add_many([_event(1, "cart_add", NOW, user="u-first", anon="shared-device"),
                         _event(2, "cart_add", NOW, anon="shared-device")])
    assert await repo.link_anonymous("shared-device", "u-second") == 1
