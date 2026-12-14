"""Ticket 581: a claim read back from the database must be a real claim, not strings."""
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.api_contracts import claim_response
from app_base.core.business_models import ClaimRecord
from app_base.core.business_repositories import SqlClaimRepository
from app_base.modules.claims.domain.entities import Claim, ClaimDecision, ClaimStatus
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository


class Financial:
    async def refund(self, payment_intent_id, amount_minor, idempotency_key):
        return {"status": "pending", "refund_id": "refund-1234"}


@pytest_asyncio.fixture
async def claims():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(ClaimRecord.__table__.create)
    yield SqlClaimRepository(async_sessionmaker(engine))
    await engine.dispose()


@pytest.mark.asyncio
async def test_a_stored_claim_is_read_back_with_its_types(claims):
    now = datetime.now(UTC)
    await claims.save(Claim("c1", "o1", "buyer-1", "damaged", now, delivered_at=now, claim_deadline=now))
    claim = await claims.get_for_order("o1")
    assert claim.status is ClaimStatus.OPEN
    assert claim.opened_at == now and claim.delivered_at == now and claim.claim_deadline == now
    assert claim_response(claim)["status"] == "open"


@pytest.mark.asyncio
async def test_a_stored_claim_can_be_decided_and_read_again(claims):
    orders = InMemoryOrderRepository()
    order = Order("o1", "s1", "c1", 5000, fulfillment_status=FulfillmentStatus.DELIVERED,
                  payment_status=PaymentStatus.HELD)
    order.metadata["delivered_at"] = datetime.now(UTC)
    await orders.create(order)
    service = FinanceService(OrderService(orders, []), claims, Financial())
    opened = await service.open_claim("o1", "buyer-1", "damaged")

    decided = await service.decide(opened.id, ClaimDecision.PARTIAL, 1000)

    body = claim_response(decided)
    assert (body["status"], body["decision"], body["amount_to_refund"]) == ("decided", "partial", 1000)
    assert await claims.list_open_order_ids() == []
