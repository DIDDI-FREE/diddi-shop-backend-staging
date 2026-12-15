"""E1: the app reports what it saw, with or without an account; nothing personal is kept."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.analytics_models import UsageEventRecord
from app_base.core.rate_limit import SlidingWindowLimiter
from app_base.main import app
from app_base.modules.analytics.application.collector import EventCollector
from app_base.modules.analytics.infra.repositories import InMemoryUsageEventRepository, SqlUsageEventRepository

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
BATCH = {"anonymous_id": "anon-12345678", "session_id": "sess-12345678",
         "context": {"platform": "android", "app_version": "1.4.0", "os_version": "14", "device_model": "SM-A546B",
                     "locale": "fr-CM"}}


def _event(event_id="evt-00000001", type_="product_view", occurred_at=NOW, **extra):
    return {"event_id": event_id, "type": type_, "occurred_at": occurred_at, **extra}


@pytest.mark.asyncio
async def test_valid_events_are_stored_with_the_device_context_and_the_account_taken_from_the_token():
    repo = InMemoryUsageEventRepository()
    accepted, ignored = await EventCollector(repo).collect(
        BATCH, [_event(product_id="p1", screen="home"), _event("evt-00000002", "cart_add", quantity=2, product_id="p1")],
        user_id="user-7", now=NOW)
    assert (accepted, ignored) == (2, 0)
    stored = repo.events["evt-00000002"]
    assert (stored.type, stored.quantity, stored.user_id, stored.platform) == ("cart_add", 2, "user-7", "android")
    assert (stored.device_model, stored.app_version, stored.anonymous_id) == ("SM-A546B", "1.4.0", "anon-12345678")
    assert stored.source == "client" and stored.received_at == NOW


@pytest.mark.asyncio
async def test_what_cannot_be_used_is_ignored_and_never_an_error():
    repo = InMemoryUsageEventRepository()
    old, future = NOW - timedelta(days=8), NOW + timedelta(hours=1)
    accepted, ignored = await EventCollector(repo).collect(BATCH, [
        _event("evt-00000001"),
        _event("evt-00000002", "purchase"),  # purchases come from the server, never from the app
        _event("evt-00000003", "brand_new_type"),
        _event("evt-00000004", occurred_at=old),
        _event("evt-00000005", occurred_at=future),
        _event("evt-00000006", occurred_at=NOW - timedelta(days=6)),  # an offline backlog is welcome
    ], user_id=None, now=NOW)
    assert (accepted, ignored) == (2, 4) and set(repo.events) == {"evt-00000001", "evt-00000006"}


@pytest.mark.asyncio
async def test_sending_the_same_event_again_counts_once():
    repo = InMemoryUsageEventRepository()
    collector = EventCollector(repo)
    assert await collector.collect(BATCH, [_event()], user_id=None, now=NOW) == (1, 0)
    assert await collector.collect(BATCH, [_event(), _event("evt-00000009")], user_id=None, now=NOW) == (1, 1)
    assert len(repo.events) == 2


@pytest_asyncio.fixture
async def sql_repo():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(UsageEventRecord.__table__.create)
    factory = async_sessionmaker(engine)
    yield SqlUsageEventRepository(factory), factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_the_database_keeps_one_row_per_event_even_when_requests_overlap(sql_repo):
    repo, factory = sql_repo
    collector = EventCollector(repo)
    batch = [_event(), _event("evt-00000002", "cart_add", quantity=1), _event()]  # a repeat inside the batch
    results = await asyncio.gather(*(collector.collect(BATCH, batch, user_id="u1", now=NOW) for _ in range(3)))
    async with factory() as session:
        count = (await session.execute(select(func.count()).select_from(UsageEventRecord))).scalar()
        row = (await session.execute(select(UsageEventRecord).where(UsageEventRecord.event_id == "evt-00000002"))).scalar_one()
    assert count == 2 and sum(accepted for accepted, _ in results) == 2
    assert (row.user_id, row.platform, row.quantity, row.source) == ("u1", "android", 1, "client")


def _payload(**changes):
    body = {"anonymous_id": "anon-12345678", "context": {"platform": "ios", "device_model": "iPhone15,3"},
            "events": [{"event_id": "evt-route-0001", "type": "product_click",
                        "occurred_at": datetime.now(UTC).isoformat(), "product_id": "p1", "screen": "search"}]}
    return {**body, **changes}


def test_the_route_answers_202_without_any_account_and_refuses_a_malformed_batch():
    with TestClient(app) as client:
        app.state.events_limiter = SlidingWindowLimiter(100)
        receipt = client.post("/v1/events", json=_payload())
        assert receipt.status_code == 202 and receipt.json() == {"accepted": 1, "ignored": 0}
        assert client.post("/v1/events", json=_payload()).json() == {"accepted": 0, "ignored": 1}  # same event again
        for bad in (
            _payload(events=[]),
            _payload(anonymous_id="x"),
            _payload(context={"platform": "windows-phone"}),
            _payload(events=[{**_payload()["events"][0], "product_id": "a b; drop table"}]),
            _payload(events=[{**_payload()["events"][0], "event_id": f"evt-many-{i:04d}"} for i in range(51)]),
        ):
            assert client.post("/v1/events", json=bad).status_code == 422
        assert client.post("/v1/events", content=b"x" * 70_000, headers={"content-type": "application/json"}).status_code == 413


def test_a_stale_token_never_loses_the_events_and_a_flood_is_slowed_down():
    with TestClient(app) as client:
        app.state.events_limiter = SlidingWindowLimiter(2)
        codes = [client.post("/v1/events", json=_payload(), headers={"Authorization": "Bearer expired.token.value"}).status_code
                 for _ in range(3)]
        assert codes == [202, 202, 429]
        assert client.post("/v1/events", json=_payload()).headers["retry-after"] == "60"
