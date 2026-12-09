"""Ticket 279: DiddiPay's refund result events (diddipay.refund.*.v1) finish the refund within seconds."""
import hashlib
import hmac
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app_base.core.settings import Settings
from app_base.modules.claims.domain.entities import Claim
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from app_base.modules.rewards.application.facts import PAID_FLAG, RewardFactReporter
from app_base.modules.rewards.infra.facts_store import InMemoryRewardFactStore
from app_base.modules.webhooks.presentation.router import router as webhooks_router
from app_base.workers.in_memory_inbox import InMemoryProcessedEvents

SECRET = "synthetic-webhook-secret"


def _order(order_id, *, refund_id="r1", expected=5_000, total=5_000, **metadata):
    data = {"delivery_request": {"customer_user_id": "buyer"}, "refund_expected_minor": expected, PAID_FLAG: True}
    if refund_id:
        data["refund_id"] = refund_id
    data.update(metadata)
    return Order(order_id, "shop", "chk", total, fulfillment_status=FulfillmentStatus.CANCELLED,
                 payment_status=PaymentStatus.REFUND_PENDING, metadata=data)


async def _world(*orders):
    repository = InMemoryOrderRepository()
    for order in orders:
        await repository.create(order)
    store = InMemoryRewardFactStore()
    order_service = OrderService(repository, [], None, RewardFactReporter(store))
    claims = InMemoryClaimRepository()
    return FinanceService(order_service, claims, object()), repository, claims, store


def _data(refund_id="r1", amount=5_000):
    return {"refund_id": refund_id, "amount": amount, "payment_intent_id": "pi", "business_reference": "diddishop:checkout:chk"}


@pytest.mark.asyncio
async def test_a_succeeded_event_settles_the_order_matched_by_refund_id():
    finance, repository, _claims, _store = await _world(_order("o1"))
    assert await finance.handle_refund_event(["o1"], "diddipay.refund.succeeded.v1", _data()) == 1
    assert (await repository.get("o1")).payment_status == PaymentStatus.REFUNDED


@pytest.mark.asyncio
async def test_a_partial_refund_is_marked_partial():
    finance, repository, _claims, _store = await _world(_order("o1", expected=2_000))
    await finance.handle_refund_event(["o1"], "diddipay.refund.succeeded.v1", _data(amount=2_000))
    assert (await repository.get("o1")).payment_status == PaymentStatus.PARTIALLY_REFUNDED


@pytest.mark.asyncio
async def test_a_replayed_event_settles_once_and_reports_one_fact():
    finance, repository, _claims, store = await _world(_order("o1"))
    assert await finance.handle_refund_event(["o1"], "diddipay.refund.succeeded.v1", _data()) == 1
    assert await finance.handle_refund_event(["o1"], "diddipay.refund.succeeded.v1", _data()) == 0
    assert (await repository.get("o1")).payment_status == PaymentStatus.REFUNDED
    assert list(store.records) == ["diddishop:order.refunded:o1"]


@pytest.mark.asyncio
async def test_the_claim_behind_the_refund_is_marked_succeeded():
    finance, _repository, claims, _store = await _world(_order("o1", refund_claim_id="cl-1"))
    await claims.save(Claim("cl-1", "o1", "buyer", "broken", None, refund_status="processing"))
    await finance.handle_refund_event(["o1"], "diddipay.refund.succeeded.v1", _data())
    assert (await claims.get("cl-1")).refund_status == "succeeded"


@pytest.mark.asyncio
async def test_a_failed_event_leaves_the_order_waiting_and_marks_it_for_support(caplog):
    finance, repository, _claims, store = await _world(_order("o1"))
    with caplog.at_level("ERROR", logger="diddi_shop.finance"):
        assert await finance.handle_refund_event(["o1"], "diddipay.refund.failed.v1", {**_data(), "provider_status": "REJECTED"}) == 0
    order = await repository.get("o1")
    assert order.payment_status == PaymentStatus.REFUND_PENDING
    assert order.metadata["refund_failed"] == {"refund_id": "r1", "provider_status": "REJECTED"}
    assert any("refund.failed" in record.getMessage() for record in caplog.records) and store.records == {}


@pytest.mark.asyncio
async def test_an_unknown_event_is_not_a_result_and_is_ignored():
    finance, repository, _claims, _store = await _world(_order("o1"))
    assert await finance.handle_refund_event(["o1"], "diddipay.refund.unknown.v1", _data()) == 0
    assert (await repository.get("o1")).payment_status == PaymentStatus.REFUND_PENDING


@pytest.mark.asyncio
async def test_only_the_order_whose_refund_it_is_gets_settled():
    finance, repository, _claims, _store = await _world(_order("o1", refund_id="r1"), _order("o2", refund_id="r2"))
    await finance.handle_refund_event(["o1", "o2"], "diddipay.refund.succeeded.v1", _data("r2"))
    assert (await repository.get("o1")).payment_status == PaymentStatus.REFUND_PENDING
    assert (await repository.get("o2")).payment_status == PaymentStatus.REFUNDED


@pytest.mark.asyncio
async def test_before_the_refund_id_is_stored_the_amount_asked_identifies_the_order():
    finance, repository, _claims, _store = await _world(
        _order("o1", refund_id=None, expected=5_000), _order("o2", refund_id=None, expected=3_000, total=3_000))
    assert await finance.handle_refund_event(["o1", "o2"], "diddipay.refund.succeeded.v1", _data("r9", 3_000)) == 1
    assert (await repository.get("o2")).payment_status == PaymentStatus.REFUNDED
    assert (await repository.get("o1")).payment_status == PaymentStatus.REFUND_PENDING


@pytest.mark.asyncio
async def test_an_ambiguous_event_is_never_guessed_the_read_back_loop_will_settle_it():
    finance, repository, _claims, _store = await _world(
        _order("o1", refund_id=None), _order("o2", refund_id=None))
    assert await finance.handle_refund_event(["o1", "o2"], "diddipay.refund.succeeded.v1", _data("r9")) == 0
    for order_id in ("o1", "o2"):
        assert (await repository.get(order_id)).payment_status == PaymentStatus.REFUND_PENDING


def _post(client, event_type, data, event_id="evt-1", signature=None):
    envelope = {"id": event_id, "type": event_type, "occurred_at": "2026-12-09T10:00:00Z", "data": data}
    body = json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode()
    good = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/internal/v1/webhooks/diddipay", content=body,
                       headers={"X-DiddiPay-Signature": signature or good, "Content-Type": "application/json"})


@pytest.mark.asyncio
async def test_the_webhook_routes_refund_events_to_finance_and_deduplicates():
    finance, repository, _claims, _store = await _world(_order("o1"))

    class Checkouts:
        async def get(self, checkout_id):
            assert checkout_id == "chk"
            return SimpleNamespace(order_ids=["o1"])

    app = FastAPI()
    app.include_router(webhooks_router)
    app.state.settings = Settings(environment="staging", diddipay_webhook_secret=SECRET)
    app.state.processed_events = InMemoryProcessedEvents()
    app.state.checkout_service = Checkouts()
    app.state.finance_service = finance
    client = TestClient(app)
    unknown = _post(client, "diddipay.refund.unknown.v1", _data(), "evt-0")
    assert unknown.json() == {"status": "processed"}
    assert (await repository.get("o1")).payment_status == PaymentStatus.REFUND_PENDING
    assert _post(client, "diddipay.refund.succeeded.v1", _data(), "evt-1").json() == {"status": "processed"}
    assert _post(client, "diddipay.refund.succeeded.v1", _data(), "evt-1").json() == {"status": "duplicate"}
    assert (await repository.get("o1")).payment_status == PaymentStatus.REFUNDED
    assert _post(client, "diddipay.refund.succeeded.v1", _data(), "evt-2", signature="bad").status_code == 401
