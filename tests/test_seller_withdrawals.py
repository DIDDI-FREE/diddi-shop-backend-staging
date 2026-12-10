"""Seller wallet W4: beneficiary, quote, reserve, DiddiPay payout, callback, reconciliation."""
import hashlib
import hmac
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app_base.core.auth_deps import Actor, current_actor
from app_base.core.errors import ConflictError
from app_base.core.settings import Settings
from app_base.modules.claims.domain.entities import Claim
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository
from app_base.modules.wallet.application.ports import PayoutGatewayError
from app_base.modules.wallet.application.use_cases import SellerWalletService, earning_key
from app_base.modules.wallet.application.withdrawals import WithdrawalService
from app_base.modules.wallet.domain.entities import WalletEntryType, WithdrawalStatus
from app_base.modules.wallet.domain.errors import (
    BeneficiaryNotConfigured,
    IdempotencyKeyReused,
    InsufficientWalletBalance,
    InvalidBeneficiary,
    PayoutCallbackInvalid,
    PayoutCallbackMismatch,
    WithdrawalBelowMinimum,
    WithdrawalFeeChanged,
    WithdrawalFeeUnavailable,
    WithdrawalBlockedByClaim,
    WithdrawalFeeExceedsAmount,
    WithdrawalNotReady,
    WithdrawalQuoteExpired,
    WithdrawalQuoteMismatch,
)
from app_base.modules.wallet.infra.repositories import InMemoryWalletRepository
from app_base.modules.wallet.presentation.router import router as wallet_router
from app_base.modules.webhooks.presentation.router import router as webhooks_router
from app_base.workers.in_memory_inbox import InMemoryProcessedEvents

PHONE = "+2250700000000"


def _http_error(status):
    return PayoutGatewayError(status)


class Gateway:
    """Fake DiddiPay: remembers what was asked; `create`, `get`, `lookup` can be set to an answer or an error."""

    def __init__(self):
        self.created = []
        self.create = "ok"
        self.get = None
        self.lookup = None
        self.on_create = None
        self.fee = 100
        self.fee_answer = None  # an Exception or a dict replaces the normal answer

    async def fee_quote(self, amount, currency):
        if isinstance(self.fee_answer, Exception):
            raise self.fee_answer
        if self.fee_answer is not None:
            return self.fee_answer
        return {"amount": amount, "fee": self.fee, "net_amount": amount - self.fee, "currency": currency}

    def remote(self, payload, status="pending", payout_id="po-1"):
        return {"id": payout_id, "status": status, "business_reference": payload["business_reference"],
                "beneficiary_reference": payload["beneficiary_reference"], "amount": payload["amount"],
                "currency": payload["currency"], "metadata": payload["metadata"]}

    async def create_payout(self, payload, idempotency_key):
        self.created.append((payload, idempotency_key))
        if self.on_create:
            await self.on_create()
        if isinstance(self.create, Exception):
            raise self.create
        return self.remote(payload, "pending" if self.create == "ok" else self.create)

    async def get_payout(self, payout_id):
        return self._answer(self.get)

    async def get_payout_by_business_reference(self, business_reference):
        return self._answer(self.lookup)

    @staticmethod
    def _answer(value):
        if isinstance(value, Exception):
            raise value
        return value


async def _world(balance=20_000, beneficiary=True, fee=100, minimum=5_000):
    shops = InMemoryShopRepository()
    shop = await ShopService(shops).create("seller-1", "Shop", "Pickup", 3.8, 11.5)
    repository = InMemoryWalletRepository()
    wallet = SellerWalletService(repository, shops)
    claims = InMemoryClaimRepository()
    gateway = Gateway()
    gateway.fee = fee
    service = WithdrawalService(repository, wallet, gateway, claims, minimum_xof=minimum,
                                reconciliation_interval_seconds=60)
    if balance:
        await repository.apply_entry(shop.id, "seller-1", WalletEntryType.ORDER_AVAILABLE, balance,
                                     idempotency_key=earning_key("o-seed"), available_delta=balance, order_id="o-seed")
    if beneficiary:
        await service.configure_beneficiary(shop.id, "seller-1", "orange", PHONE)
    return shop, repository, service, gateway, claims


async def _balances(repository, shop):
    wallet = await repository.get_by_shop(shop.id)
    return wallet.pending_balance, wallet.available_balance, wallet.reserved_balance


def _callback(withdrawal, status, **override):
    data = {"payout_id": "po-1", "business_reference": withdrawal.business_reference, "beneficiary_reference": withdrawal.shop_id,
            "amount": withdrawal.requested_amount_minor, "currency": "XOF", "status": status,
            "metadata": {"owner_module": "diddishop", "withdrawal_id": withdrawal.id, "shop_id": withdrawal.shop_id}}
    data.update(override)
    return data


@pytest.mark.asyncio
async def test_the_beneficiary_is_validated_and_stored():
    shop, repository, service, _gateway, _claims = await _world(beneficiary=False)
    with pytest.raises(InvalidBeneficiary):
        await service.configure_beneficiary(shop.id, "seller-1", "paypal", PHONE)
    with pytest.raises(InvalidBeneficiary):
        await service.configure_beneficiary(shop.id, "seller-1", "orange", "0700000000")
    with pytest.raises(ConflictError):
        await service.configure_beneficiary(shop.id, "intruder", "orange", PHONE)
    with pytest.raises(InvalidBeneficiary):  # DiddiPay cannot pay out to Wave
        await service.configure_beneficiary(shop.id, "seller-1", "wave", PHONE)
    await service.configure_beneficiary(shop.id, "seller-1", " MTN ", PHONE)
    assert (await repository.get_by_shop(shop.id)).beneficiary == {"type": "mobile_money", "network": "mtn", "phone": PHONE}


@pytest.mark.asyncio
async def test_quote_applies_shops_minimum_and_fee():
    shop, _repository, service, _gateway, _claims = await _world()
    quote = await service.create_quote(shop.id, "seller-1", 10_000)
    assert (quote.requested_amount_minor, quote.provider_fee_minor, quote.payout_amount_minor) == (10_000, 100, 9_900)
    with pytest.raises(WithdrawalBelowMinimum) as below:
        await service.create_quote(shop.id, "seller-1", 4_999)
    assert below.value.details == {"minimum_amount_minor": 5_000}
    _shop, _r, free, _g, _c = await _world(fee=6_000)
    with pytest.raises(WithdrawalFeeExceedsAmount):
        await free.create_quote(_shop.id, "seller-1", 5_000)


@pytest.mark.asyncio
async def test_the_money_is_reserved_before_diddipay_is_called_and_the_payout_carries_the_gross_amount_and_the_fee():
    shop, repository, service, gateway, _claims = await _world()
    seen = {}

    async def while_calling():
        seen["balances"] = await _balances(repository, shop)

    gateway.on_create = while_calling
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    assert seen["balances"] == (0, 10_000, 10_000)  # reserved before the call
    payload, key = gateway.created[0]
    assert key == "key-0001"
    assert payload["amount"] == 10_000 and payload["expected_fee"] == 100 and payload["beneficiary_reference"] == shop.id
    assert (withdrawal.requested_amount_minor, withdrawal.provider_fee_minor, withdrawal.payout_amount_minor) == (10_000, 100, 9_900)
    assert payload["beneficiary_destination"] == {"type": "mobile_money", "network": "orange", "phone": PHONE}
    assert payload["business_reference"] == f"diddishop:shop:{shop.id}:withdrawal:{withdrawal.id}"
    assert payload["metadata"]["owner_module"] == "diddishop" and payload["metadata"]["requested_amount"] == 10_000
    assert withdrawal.status == WithdrawalStatus.PENDING and withdrawal.remote_payout_id == "po-1"


@pytest.mark.asyncio
async def test_a_success_callback_spends_the_reserve_once_even_if_replayed():
    shop, repository, service, _gateway, _claims = await _world()
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    await service.handle_payout_event("payout.succeeded", _callback(withdrawal, "succeeded"))
    await service.handle_payout_event("payout.succeeded", _callback(withdrawal, "succeeded"))
    assert await _balances(repository, shop) == (0, 10_000, 0)
    types = [e.entry_type for e in repository.entries]
    assert types.count(WalletEntryType.WITHDRAWAL_SUCCEEDED) == 1 and types.count(WalletEntryType.WITHDRAWAL_RESERVED) == 1
    assert (await service.get_withdrawal(shop.id, "seller-1", withdrawal.id)).status == WithdrawalStatus.SUCCEEDED


@pytest.mark.asyncio
async def test_a_failed_callback_gives_the_reserve_back():
    shop, repository, service, _gateway, _claims = await _world()
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    await service.handle_payout_event("payout.failed", _callback(withdrawal, "failed", failure_reason="insufficient_funds"))
    assert await _balances(repository, shop) == (0, 20_000, 0)
    assert (await service.get_withdrawal(shop.id, "seller-1", withdrawal.id)).failure_reason == "insufficient_funds"


@pytest.mark.asyncio
async def test_a_disputed_payout_keeps_the_money_reserved_for_a_human():
    shop, repository, service, _gateway, _claims = await _world()
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    await service.handle_payout_event("payout.disputed", _callback(withdrawal, "disputed"))
    assert await _balances(repository, shop) == (0, 10_000, 10_000)
    assert await service.reconcile_due() == 0  # final: not read again


@pytest.mark.asyncio
async def test_not_enough_available_money_refuses_without_calling_diddipay():
    shop, repository, service, gateway, _claims = await _world(balance=6_000)
    with pytest.raises(InsufficientWalletBalance) as short:
        await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    assert short.value.details == {"available_minor": 6_000}
    assert gateway.created == [] and await _balances(repository, shop) == (0, 6_000, 0)


@pytest.mark.asyncio
async def test_a_negative_balance_blocks_withdrawals():
    shop, repository, service, gateway, _claims = await _world(balance=6_000)
    await repository.apply_entry(shop.id, "seller-1", WalletEntryType.ORDER_REVERSED, 9_000,
                                 idempotency_key="reversal", available_delta=-9_000)
    with pytest.raises(InsufficientWalletBalance):
        await service.request_withdrawal(shop.id, "seller-1", 5_000, "key-0001")
    assert gateway.created == []


@pytest.mark.asyncio
async def test_no_beneficiary_no_withdrawal():
    shop, _repository, service, gateway, _claims = await _world(beneficiary=False)
    with pytest.raises(BeneficiaryNotConfigured):
        await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    assert gateway.created == []


@pytest.mark.asyncio
async def test_a_replayed_request_returns_the_same_withdrawal_and_calls_diddipay_once():
    shop, repository, service, gateway, _claims = await _world()
    first = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    again = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    assert again.id == first.id and len(gateway.created) == 1
    assert await _balances(repository, shop) == (0, 10_000, 10_000)
    with pytest.raises(IdempotencyKeyReused):
        await service.request_withdrawal(shop.id, "seller-1", 5_000, "key-0001")


@pytest.mark.asyncio
async def test_a_confirmed_quote_must_be_live_and_for_the_same_amount():
    shop, _repository, service, gateway, _claims = await _world()
    quote = await service.create_quote(shop.id, "seller-1", 10_000)
    with pytest.raises(WithdrawalQuoteMismatch):
        await service.request_withdrawal(shop.id, "seller-1", 9_000, "key-0001", quote.id)
    with pytest.raises(WithdrawalQuoteExpired):
        await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001", "unknown")
    assert (await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001", quote.id)).payout_amount_minor == 9_900
    assert len(gateway.created) == 1


@pytest.mark.asyncio
async def test_an_open_claim_on_a_credited_order_blocks_withdrawals_but_another_shops_does_not():
    shop, _repository, service, gateway, claims = await _world()
    await claims.save(Claim("c-other", "o-elsewhere", "buyer", "x", None))  # not credited to this shop
    assert (await service.request_withdrawal(shop.id, "seller-1", 5_000, "key-0001")).id
    await claims.save(Claim("c-1", "o-seed", "buyer", "broken", None))
    with pytest.raises(WithdrawalBlockedByClaim):
        await service.request_withdrawal(shop.id, "seller-1", 5_000, "key-0002")
    assert len(gateway.created) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [_http_error(503), _http_error(401), _http_error(429), httpx.ConnectTimeout("slow")])
async def test_an_unknown_result_keeps_the_money_reserved_and_waits_for_the_reconciliation(failure):
    shop, repository, service, gateway, _claims = await _world()
    gateway.create = failure
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    assert withdrawal.status == WithdrawalStatus.PROCESSING and withdrawal.next_reconciliation_at is not None
    assert await _balances(repository, shop) == (0, 10_000, 10_000)


@pytest.mark.asyncio
async def test_a_final_refusal_releases_the_reserve_at_once():
    shop, repository, service, gateway, _claims = await _world()
    gateway.create = _http_error(422)
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    assert withdrawal.status == WithdrawalStatus.FAILED and withdrawal.failure_reason == "diddipay_refused_422"
    assert await _balances(repository, shop) == (0, 20_000, 0)


@pytest.mark.asyncio
async def test_the_reconciliation_reads_a_lost_answer_back_by_business_reference():
    shop, repository, service, gateway, _claims = await _world()
    gateway.create = httpx.ReadTimeout("lost")
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    gateway.lookup = gateway.remote(gateway.created[0][0], "succeeded")
    stored = await repository.get_withdrawal(withdrawal.id)
    stored.next_reconciliation_at = stored.created_at  # due
    await repository.save_withdrawal(stored)
    assert await service.reconcile_due() == 1
    assert await _balances(repository, shop) == (0, 10_000, 0)
    assert (await repository.get_withdrawal(withdrawal.id)).status == WithdrawalStatus.SUCCEEDED


@pytest.mark.asyncio
async def test_a_payout_diddipay_never_created_is_created_again_with_the_same_key():
    shop, repository, service, gateway, _claims = await _world()
    gateway.create = httpx.ReadTimeout("lost")
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    gateway.lookup = _http_error(404)
    gateway.create = "succeeded"
    stored = await repository.get_withdrawal(withdrawal.id)
    stored.next_reconciliation_at = stored.created_at
    await repository.save_withdrawal(stored)
    assert await service.reconcile_due() == 1
    assert [key for _payload, key in gateway.created] == ["key-0001", "key-0001"]
    assert await _balances(repository, shop) == (0, 10_000, 0)


@pytest.mark.asyncio
async def test_a_failed_read_back_is_retried_later_not_lost():
    shop, repository, service, gateway, _claims = await _world()
    gateway.create = httpx.ReadTimeout("lost")
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    gateway.lookup = _http_error(503)
    stored = await repository.get_withdrawal(withdrawal.id)
    stored.next_reconciliation_at = stored.created_at
    await repository.save_withdrawal(stored)
    assert await service.reconcile_due() == 0
    again = await repository.get_withdrawal(withdrawal.id)
    assert again.status == WithdrawalStatus.PROCESSING and again.reconciliation_attempts == 1
    assert await _balances(repository, shop) == (0, 10_000, 10_000)


@pytest.mark.asyncio
async def test_callbacks_that_do_not_match_the_withdrawal_are_refused():
    shop, repository, service, _gateway, _claims = await _world()
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    with pytest.raises(PayoutCallbackMismatch):
        await service.handle_payout_event("payout.succeeded", _callback(withdrawal, "succeeded", amount=1))
    with pytest.raises(PayoutCallbackMismatch):
        await service.handle_payout_event("payout.failed", _callback(withdrawal, "succeeded"))
    with pytest.raises(PayoutCallbackMismatch):
        await service.handle_payout_event("payout.succeeded", _callback(withdrawal, "succeeded", metadata={"owner_module": "diddifood"}))
    incomplete = _callback(withdrawal, "succeeded")
    incomplete.pop("amount")
    with pytest.raises(PayoutCallbackInvalid):
        await service.handle_payout_event("payout.succeeded", incomplete)
    with pytest.raises(WithdrawalNotReady):
        await service.handle_payout_event("payout.succeeded", _callback(withdrawal, "succeeded", payout_id="po-x", business_reference="diddishop:shop:x:withdrawal:y"))
    assert await _balances(repository, shop) == (0, 10_000, 10_000)  # nothing moved


@pytest.mark.asyncio
async def test_a_final_withdrawal_cannot_change_its_mind():
    shop, _repository, service, _gateway, _claims = await _world()
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    await service.handle_payout_event("payout.succeeded", _callback(withdrawal, "succeeded"))
    with pytest.raises(PayoutCallbackMismatch):
        await service.handle_payout_event("payout.failed", _callback(withdrawal, "failed"))


def _app(service, wallet_service=None):
    app = FastAPI()
    app.include_router(wallet_router)
    app.state.withdrawal_service = service
    app.state.wallet_service = wallet_service or service.wallet
    app.dependency_overrides[current_actor] = lambda: Actor("seller-1", "user")
    return app


@pytest.mark.asyncio
async def test_routes_configure_quote_withdraw_and_read():
    shop, _repository, service, gateway, _claims = await _world(beneficiary=False)
    client = TestClient(_app(service))
    base = f"/v1/seller/shops/{shop.id}/wallet"
    body = client.put(f"{base}/beneficiary", json={"network": "mtn", "phone": PHONE}).json()
    assert body["beneficiary"] == {"network": "mtn", "phone_masked": "+225****00"} and body["beneficiary_configured"]
    quote = client.post(f"{base}/withdrawal-quotes", json={"amount_minor": 10_000}).json()
    assert (quote["fee_minor"], quote["payout_minor"]) == (100, 9_900)
    created = client.post(f"{base}/withdrawals", json={"amount_minor": 10_000, "quote_id": quote["quote_id"]},
                          headers={"Idempotency-Key": "client-key-1"}).json()
    assert created["status"] == "pending" and created["requested_minor"] == 10_000
    assert gateway.created[0][1] == f"diddishop:withdrawal:{shop.id}:client-key-1"
    assert client.get(f"{base}/withdrawals/{created['id']}").json()["id"] == created["id"]
    assert [w["id"] for w in client.get(f"{base}/withdrawals").json()["items"]] == [created["id"]]
    assert client.get(f"{base}").json()["reserved_minor"] == 10_000
    assert client.post(f"{base}/withdrawals", json={"amount_minor": 10_000}).status_code == 422  # key required


SECRET = "synthetic-webhook-secret"


@pytest.mark.asyncio
async def test_the_diddipay_webhook_routes_payout_events_to_the_wallet():
    shop, repository, service, _gateway, _claims = await _world()
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    app = FastAPI()
    app.include_router(webhooks_router)
    app.state.settings = Settings(environment="staging", diddipay_webhook_secret=SECRET)
    app.state.withdrawal_service = service
    app.state.processed_events = InMemoryProcessedEvents()
    envelope = {"id": "evt-1", "type": "payout.succeeded", "occurred_at": "2026-12-08T10:00:00Z",
                "data": _callback(withdrawal, "succeeded")}
    body = json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode()
    headers = {"X-DiddiPay-Signature": hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest(),
               "Content-Type": "application/json"}
    client = TestClient(app)
    assert client.post("/internal/v1/webhooks/diddipay", content=body, headers=headers).json() == {"status": "processed"}
    assert client.post("/internal/v1/webhooks/diddipay", content=body, headers=headers).json() == {"status": "duplicate"}
    assert await _balances(repository, shop) == (0, 10_000, 0)
    assert client.post("/internal/v1/webhooks/diddipay", content=body, headers={**headers, "X-DiddiPay-Signature": "bad"}).status_code == 401


@pytest.mark.asyncio
async def test_the_older_failure_code_field_is_still_read_when_failure_reason_is_absent():
    shop, _repository, service, _gateway, _claims = await _world()
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    await service.handle_payout_event("payout.failed", _callback(withdrawal, "failed", failure_code="operator_refused"))
    assert (await service.get_withdrawal(shop.id, "seller-1", withdrawal.id)).failure_reason == "operator_refused"


@pytest.mark.asyncio
async def test_a_failed_payout_without_any_reason_gets_a_generic_one():
    shop, _repository, service, _gateway, _claims = await _world()
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    await service.handle_payout_event("payout.failed", _callback(withdrawal, "failed"))
    assert (await service.get_withdrawal(shop.id, "seller-1", withdrawal.id)).failure_reason == "payout_failed"


# ---------------------------------------------------------------- the fee is DiddiPay's (ticket 429)
@pytest.mark.asyncio
async def test_the_fee_is_whatever_diddipay_quotes_and_follows_its_changes():
    shop, _repository, service, gateway, _claims = await _world()
    gateway.fee = 0  # DiddiPay has no fee rule yet
    assert (await service.create_quote(shop.id, "seller-1", 10_000)).payout_amount_minor == 10_000
    gateway.fee = 250
    quote = await service.create_quote(shop.id, "seller-1", 10_000)
    assert (quote.provider_fee_minor, quote.payout_amount_minor) == (250, 9_750)


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [
    PayoutGatewayError(404), PayoutGatewayError(500), httpx.ReadTimeout("slow"), {"fee": 100},
    {"fee": 100, "net_amount": 9_000}, {"fee": "100", "net_amount": "9900"}, {"fee": -5, "net_amount": 10_005},
])
async def test_without_a_trustworthy_fee_quote_nothing_is_promised_or_reserved(answer):
    shop, repository, service, gateway, _claims = await _world()
    gateway.fee_answer = answer
    with pytest.raises(WithdrawalFeeUnavailable):
        await service.create_quote(shop.id, "seller-1", 10_000)
    with pytest.raises(WithdrawalFeeUnavailable):
        await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    assert await _balances(repository, shop) == (0, 20_000, 0) and not gateway.created


@pytest.mark.asyncio
async def test_without_a_payout_gateway_there_is_no_fee_to_show():
    shop, _repository, service, _gateway, _claims = await _world()
    service.gateway = None
    with pytest.raises(WithdrawalFeeUnavailable):
        await service.create_quote(shop.id, "seller-1", 10_000)


@pytest.mark.asyncio
async def test_a_fee_that_moved_since_the_quote_is_refused_before_anything_is_reserved():
    shop, repository, service, gateway, _claims = await _world()
    quote = await service.create_quote(shop.id, "seller-1", 10_000)
    gateway.fee = 300
    with pytest.raises(WithdrawalFeeChanged) as changed:
        await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001", quote.id)
    assert changed.value.details == {"expected_fee_minor": 100, "fee_minor": 300}
    assert await _balances(repository, shop) == (0, 20_000, 0) and not gateway.created


@pytest.mark.asyncio
@pytest.mark.parametrize("code,reason", [
    ("PAYOUT_FEE_CHANGED", "payout_fee_changed"), ("PAYOUT_AMOUNT_BELOW_FEE", "payout_amount_below_fee"),
])
async def test_a_fee_refusal_from_the_payout_call_gives_the_full_amount_back(code, reason):
    shop, repository, service, gateway, _claims = await _world()
    gateway.create = PayoutGatewayError(409, code)
    withdrawal = await service.request_withdrawal(shop.id, "seller-1", 10_000, "key-0001")
    assert withdrawal.status == WithdrawalStatus.FAILED and withdrawal.failure_reason == reason
    assert await _balances(repository, shop) == (0, 20_000, 0)


@pytest.mark.asyncio
async def test_the_phone_rule_is_the_same_as_diddipays():
    shop, _repository, service, _gateway, _claims = await _world(beneficiary=False)
    with pytest.raises(InvalidBeneficiary):
        await service.configure_beneficiary(shop.id, "seller-1", "orange", "+0700000000")


@pytest.mark.asyncio
async def test_the_gateway_reads_diddipays_error_code_and_asks_the_right_endpoint():
    from app_base.integrations.payout_gateway import DiddiPayPayoutGateway

    asked = []

    class Adapter:
        async def payout_fee_quote(self, amount, currency):
            asked.append((amount, currency))
            raise httpx.HTTPStatusError(
                "x", request=httpx.Request("GET", "http://t"),
                response=httpx.Response(409, json={"error": {"code": "PAYOUT_FEE_CHANGED", "details": {}}}),
            )

    with pytest.raises(PayoutGatewayError) as refused:
        await DiddiPayPayoutGateway(Adapter()).fee_quote(10_000, "XOF")
    assert asked == [(10_000, "XOF")] and (refused.value.status_code, refused.value.code) == (409, "PAYOUT_FEE_CHANGED")
