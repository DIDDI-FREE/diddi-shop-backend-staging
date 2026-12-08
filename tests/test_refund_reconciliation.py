"""Ticket 253: a refund asked to DiddiPay ends in REFUNDED, without a callback from DiddiPay."""
import asyncio

import pytest

from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from app_base.workers.refund_reconciliation import run_refund_reconciliation


class Financial:
    def __init__(self, refund_status="processing", refunded_amount=0, fail_refund=False):
        self.refund_status = refund_status
        self.refunded_amount = refunded_amount
        self.fail_refund = fail_refund
        self.refunds = []
        self.reads = 0

    async def refund(self, payment_intent_id, amount_minor, idempotency_key):
        if self.fail_refund:
            raise RuntimeError("DiddiPay unavailable")
        self.refunds.append((payment_intent_id, amount_minor, idempotency_key))
        return {"refund_id": "refund-1", "status": self.refund_status}

    async def get_payment_intent(self, payment_intent_id):
        self.reads += 1
        return {"refunded_amount": self.refunded_amount}


async def _paid_order(total=1000):
    repo = InMemoryOrderRepository()
    order = Order("o1", "s1", "c1", total, fulfillment_status=FulfillmentStatus.TO_CONFIRM,
                  payment_status=PaymentStatus.HELD)
    order.metadata["payment_intent_id"] = "pi-1"
    await repo.create(order)
    return repo


def _service(repo, financial):
    return FinanceService(OrderService(repo, []), InMemoryClaimRepository(), financial)


@pytest.mark.asyncio
async def test_refund_already_succeeded_in_the_response_settles_the_order_at_once():
    repo = await _paid_order()
    order = await _service(repo, Financial(refund_status="succeeded")).cancel("o1", "buyer")
    assert order.fulfillment_status == FulfillmentStatus.CANCELLED
    assert order.payment_status == PaymentStatus.REFUNDED


@pytest.mark.asyncio
async def test_processing_refund_stays_pending_then_the_sweep_settles_it_once_money_is_back():
    repo = await _paid_order()
    financial = Financial()
    service = _service(repo, financial)
    assert (await service.cancel("o1", "buyer")).payment_status == PaymentStatus.REFUND_PENDING
    assert await service.reconcile_pending_refunds() == 0
    assert (await repo.get("o1")).payment_status == PaymentStatus.REFUND_PENDING
    financial.refunded_amount = 1000
    assert await service.reconcile_pending_refunds() == 1
    assert (await repo.get("o1")).payment_status == PaymentStatus.REFUNDED
    assert await service.reconcile_pending_refunds() == 0
    assert len(financial.refunds) == 1


@pytest.mark.asyncio
async def test_partly_refunded_intent_is_not_settled():
    repo = await _paid_order()
    financial = Financial()
    service = _service(repo, financial)
    await service.cancel("o1", "buyer")
    financial.refunded_amount = 400
    assert await service.reconcile_pending_refunds() == 0
    assert (await repo.get("o1")).payment_status == PaymentStatus.REFUND_PENDING


@pytest.mark.asyncio
async def test_refund_never_requested_after_a_failure_is_requested_again_by_the_sweep():
    repo = await _paid_order()
    financial = Financial(fail_refund=True)
    service = _service(repo, financial)
    with pytest.raises(RuntimeError):
        await service.cancel("o1", "buyer")
    stuck = await repo.get("o1")
    assert stuck.payment_status == PaymentStatus.REFUND_PENDING
    assert "refund_operation" not in stuck.metadata
    financial.fail_refund = False
    financial.refund_status = "succeeded"
    assert await service.reconcile_pending_refunds() == 1
    assert (await repo.get("o1")).payment_status == PaymentStatus.REFUNDED
    assert financial.refunds == [("pi-1", 1000, "shop:refund:o1:1")]


@pytest.mark.asyncio
async def test_one_failing_order_does_not_stop_the_others():
    repo = await _paid_order()
    second = Order("o2", "s1", "c2", 500, fulfillment_status=FulfillmentStatus.CANCELLED,
                   payment_status=PaymentStatus.REFUND_PENDING)
    second.metadata.update({"payment_intent_id": "pi-2", "refund_operation": "x", "refund_expected_minor": 500})
    await repo.create(second)
    first = await repo.get("o1")
    first.payment_status = PaymentStatus.REFUND_PENDING
    first.metadata.update({"refund_operation": "y", "refund_expected_minor": 1000})
    financial = Financial(refunded_amount=1000)
    original = financial.get_payment_intent

    async def flaky(intent_id):
        if intent_id == "pi-1":
            raise RuntimeError("boom")
        return await original(intent_id)

    financial.get_payment_intent = flaky
    assert await _service(repo, financial).reconcile_pending_refunds() == 1
    assert (await repo.get("o2")).payment_status == PaymentStatus.REFUNDED
    assert (await repo.get("o1")).payment_status == PaymentStatus.REFUND_PENDING


@pytest.mark.asyncio
async def test_background_loop_runs_the_sweep_and_survives_an_error():
    calls = []

    class Finance:
        async def reconcile_pending_refunds(self):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("first cycle fails")
            return 1

    task = asyncio.create_task(run_refund_reconciliation(Finance(), 0.01))
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(calls) >= 2


@pytest.mark.asyncio
async def test_partial_claim_refund_settles_as_partially_refunded_and_updates_the_claim():
    from datetime import UTC, datetime

    from app_base.modules.claims.domain.entities import ClaimDecision

    repo = InMemoryOrderRepository()
    order = Order("o1", "s1", "c1", 1000, fulfillment_status=FulfillmentStatus.DELIVERED,
                  payment_status=PaymentStatus.HELD)
    order.metadata.update({"payment_intent_id": "pi-1", "delivered_at": datetime.now(UTC)})
    await repo.create(order)
    financial = Financial()
    service = _service(repo, financial)
    claim = await service.open_claim("o1", "buyer-1", "damaged")
    decided = await service.decide(claim.id, ClaimDecision.PARTIAL, 300)
    assert decided.refund_status == "processing"
    assert (await repo.get("o1")).payment_status == PaymentStatus.REFUND_PENDING
    financial.refunded_amount = 300
    assert await service.reconcile_pending_refunds() == 1
    assert (await repo.get("o1")).payment_status == PaymentStatus.PARTIALLY_REFUNDED
    final = await service.claims.get(claim.id)
    assert final.refund_status == "succeeded" and final.refunded_at is not None
