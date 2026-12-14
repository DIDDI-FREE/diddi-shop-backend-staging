"""Ticket 581: the back-office decision must answer 200 with the real (SQL) idempotency store, and replay."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.durable_stores import SqlIdempotencyStore
from app_base.core.errors import ClaimAlreadyOpenError
from app_base.core.platform_models import Base
from app_base.modules.admin.presentation.router import AdminDecisionRequest, decide_claim
from app_base.modules.claims.domain.entities import Claim, ClaimDecision, ClaimStatus
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository


@pytest_asyncio.fixture
async def sql_store():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine)
    yield lambda scope: SqlIdempotencyStore(sessions, scope)
    await engine.dispose()


@pytest.mark.asyncio
async def test_a_decision_answers_and_is_replayed_with_the_same_key(sql_store):
    calls = []

    class Admin:
        async def decide_claim(self, claim_id, decision, amount, actor, reason):
            calls.append(claim_id)
            now = datetime.now(UTC)
            return Claim(claim_id, "o1", "buyer-1", "damaged", now, status=ClaimStatus.DECIDED,
                         decision=decision, amount_to_refund=amount, decided_at=now, delivered_at=now)

    state = SimpleNamespace(idempotency_store_factory=sql_store, admin_service=Admin())
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    body = AdminDecisionRequest(decision=ClaimDecision.PARTIAL, amount_to_refund=1000, reason="damaged item")
    actor = SimpleNamespace(subject="admin-1")

    first = await decide_claim("claim-1", body, request, actor, "key-1")
    again = await decide_claim("claim-1", body, request, actor, "key-1")

    assert first["status"] == "decided" and again == first
    assert calls == ["claim-1"]  # the replay does not decide twice


@pytest.mark.asyncio
async def test_a_second_claim_on_a_disputed_order_says_a_claim_is_open():
    orders = InMemoryOrderRepository()
    order = Order("o1", "s1", "c1", 5000, fulfillment_status=FulfillmentStatus.DELIVERED,
                  payment_status=PaymentStatus.HELD)
    await orders.create(order)
    service = FinanceService(OrderService(orders, []), InMemoryClaimRepository(), financial=None)
    await service.open_claim("o1", "buyer-1", "damaged")

    with pytest.raises(ClaimAlreadyOpenError):
        await service.open_claim("o1", "buyer-1", "damaged")
