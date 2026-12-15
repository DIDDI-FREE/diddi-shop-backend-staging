"""Digital products, lot 4: a full refund ends the access; support sees whether the document was read."""

from types import SimpleNamespace

import pytest

from app_base.core.auth_deps import Actor
from app_base.modules.claims.domain.entities import ClaimDecision
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.claims.presentation.router import get_claim
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.library.application.reader import PageRateLimiter, ReaderService
from app_base.modules.orders.domain.entities import PaymentStatus
from tests.test_digital_purchase import _buy, _pay, _world
from app_base.modules.cart.domain.entities import CartLine


class Financial:
    async def refund(self, payment_intent_id, amount_minor, idempotency_key):
        return {"refund_id": "refund-1", "status": "succeeded"}

    async def get_payment_intent(self, payment_intent_id):
        return {"status": "succeeded", "refunded_amount": 0}


async def _bought():
    w = await _world()
    checkout = await _buy(w, [CartLine("guide", "shop-1", 1)])
    order_id = checkout.order_ids[0]
    await _pay(w, order_id)
    return w, order_id


@pytest.mark.asyncio
async def test_a_full_refund_ends_the_access_and_lets_the_buyer_buy_again():
    w, order_id = await _bought()
    assert await w.library.owns("buyer", "guide")
    await w.order_service.apply_payment_event(order_id, "payment.refunded", {"partial": False})
    assert not await w.library.owns("buyer", "guide")
    [entitlement] = await w.library.list_for_buyer("buyer")
    assert entitlement.status.value == "revoked" and entitlement.revoked_at is not None


@pytest.mark.asyncio
async def test_a_partial_refund_keeps_the_access():
    w, order_id = await _bought()
    await w.order_service.apply_payment_event(order_id, "payment.refunded", {"partial": True})
    assert await w.library.owns("buyer", "guide")


@pytest.mark.asyncio
async def test_a_claim_won_by_the_buyer_closes_the_document_to_them():
    w, order_id = await _bought()
    finance = FinanceService(w.order_service, InMemoryClaimRepository(), Financial())
    claim = await finance.open_claim(order_id, "buyer", "not as described")
    await finance.decide(claim.id, ClaimDecision.BUYER)
    assert (await w.orders.get(order_id)).payment_status == PaymentStatus.REFUNDED
    assert not await w.library.owns("buyer", "guide")
    reader = ReaderService(w.library, w.orders, w.products, None, None, PageRateLimiter(10))
    with pytest.raises(Exception, match="not found"):
        await reader.page((await w.library.list_for_buyer("buyer"))[0].id, 1, "buyer")


@pytest.mark.asyncio
async def test_only_operators_see_whether_the_document_was_read():
    w, order_id = await _bought()
    [entitlement] = await w.library.list_for_buyer("buyer")
    await w.library.record_read(entitlement.id)
    await w.library.record_read(entitlement.id)
    claims = InMemoryClaimRepository()
    finance = FinanceService(w.order_service, claims, Financial())
    await finance.open_claim(order_id, "buyer", "bad")
    state = SimpleNamespace(
        claim_repository=claims, entitlement_repository=w.library, order_service=w.order_service,
        shop_service=SimpleNamespace(get=lambda _id: _shop()),
    )
    request = SimpleNamespace(app=SimpleNamespace(state=state))

    seen_by_support = await get_claim(order_id, request, Actor("agent", "support"))
    seen_by_buyer = await get_claim(order_id, request, Actor("buyer", "user"))

    [reading] = seen_by_support["document_reading"]
    assert (reading["product_id"], reading["pages_read"], reading["status"]) == ("guide", 2, "active")
    assert reading["first_read_at"] is not None
    assert seen_by_buyer.get("document_reading") is None


async def _shop():
    return SimpleNamespace(owner_id="seller-1")
