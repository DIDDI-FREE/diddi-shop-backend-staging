"""Seller withdrawals: quote, reserve, DiddiPay payout, callback, reconciliation.

Modelled on DiddiFood's restaurant wallet. The money is reserved BEFORE DiddiPay is called, so a
slow, lost or unknown answer never lets the seller spend it twice; a worker then reads the payout
back until it ends. A refusal that can only be final (4xx) gives the reserve back at once.
"""

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from app_base.modules.wallet.application.ports import PayoutGateway, PayoutGatewayError
from app_base.modules.wallet.domain.entities import (
    FINAL_WITHDRAWAL_STATUSES,
    InsufficientBalance,
    Withdrawal,
    WithdrawalQuote,
    WithdrawalStatus,
)
from app_base.modules.wallet.domain.errors import (
    BeneficiaryNotConfigured,
    IdempotencyKeyReused,
    InsufficientWalletBalance,
    InvalidBeneficiary,
    PayoutCallbackInvalid,
    PayoutCallbackMismatch,
    WithdrawalBelowMinimum,
    WithdrawalBlockedByClaim,
    WithdrawalFeeChanged,
    WithdrawalFeeExceedsAmount,
    WithdrawalFeeUnavailable,
    WithdrawalNotFound,
    WithdrawalNotReady,
    WithdrawalQuoteExpired,
    WithdrawalQuoteMismatch,
)

logger = logging.getLogger("diddi_shop.withdrawals")

# DiddiPay pays out through PawaPay only: `wave` is not available for payouts (ticket 323 reply).
NETWORKS = {"orange", "mtn", "moov"}
PHONE = re.compile(r"^\+[1-9]\d{7,14}$")  # same rule as DiddiPay
# A 4xx other than these can only be final: the payout will never exist.
RETRYABLE_CLIENT_ERRORS = {401, 403, 408, 425, 429}
FEE_REFUSALS = {"PAYOUT_FEE_CHANGED": "payout_fee_changed", "PAYOUT_AMOUNT_BELOW_FEE": "payout_amount_below_fee"}


def mask_phone(phone: str) -> str:
    return f"{phone[:4]}****{phone[-2:]}" if len(phone) > 8 else "****"


class WithdrawalService:
    def __init__(
        self, repository, wallet, gateway: PayoutGateway | None, claims, *, minimum_xof: int,
        quote_ttl_seconds: int = 900, reconciliation_interval_seconds: int = 60,
    ) -> None:
        self.repository = repository
        self.wallet = wallet  # SellerWalletService: ownership of a shop
        self.gateway = gateway
        self.claims = claims
        self.minimum = minimum_xof
        self.quote_ttl = quote_ttl_seconds
        self.interval = reconciliation_interval_seconds

    # ------------------------------------------------------------------ beneficiary
    async def configure_beneficiary(self, shop_id: str, actor_id: str, network: str, phone: str):
        shop = await self.wallet.ensure_owner(shop_id, actor_id)
        network, phone = network.strip().lower(), phone.strip()
        if network not in NETWORKS:
            raise InvalidBeneficiary(f"network must be one of {sorted(NETWORKS)}")
        if not PHONE.match(phone):
            raise InvalidBeneficiary("phone must be in international format, for example +2250700000000")
        return await self.repository.set_beneficiary(shop_id, shop.owner_id, {"type": "mobile_money", "network": network, "phone": phone})

    # ------------------------------------------------------------------ quotes
    async def _amounts(self, requested: int) -> tuple[int, int, int]:
        """(gross, fee, net). The minimum is ours; the fee is DiddiPay's, asked every time, never kept or computed."""
        if requested < self.minimum:
            raise WithdrawalBelowMinimum(
                f"the minimum withdrawal is {self.minimum} XOF", details={"minimum_amount_minor": self.minimum}
            )
        if self.gateway is None:
            raise WithdrawalFeeUnavailable("DiddiPay is not configured, the withdrawal fee is unknown")
        try:
            answer = await self.gateway.fee_quote(requested, "XOF")
            fee, net = answer["fee"], answer["net_amount"]
        except PayoutGatewayError as exc:
            raise WithdrawalFeeUnavailable(f"DiddiPay could not quote the fee ({exc.status_code})") from exc
        except (KeyError, TypeError) as exc:
            raise WithdrawalFeeUnavailable("DiddiPay answered the fee quote without fee and net_amount") from exc
        except Exception as exc:  # timeout, network
            raise WithdrawalFeeUnavailable("DiddiPay could not be reached to quote the fee") from exc
        if not (isinstance(fee, int) and isinstance(net, int)) or fee < 0 or net != requested - fee:
            raise WithdrawalFeeUnavailable("DiddiPay answered an inconsistent fee quote")
        if net <= 0:
            raise WithdrawalFeeExceedsAmount("the fee is higher than the amount", details={"fee_minor": fee})
        return requested, fee, net

    async def create_quote(self, shop_id: str, actor_id: str, requested: int) -> WithdrawalQuote:
        await self.wallet.ensure_owner(shop_id, actor_id)
        requested, fee, payout = await self._amounts(requested)
        quote = WithdrawalQuote(shop_id, requested, fee, payout, datetime.now(UTC) + timedelta(seconds=self.quote_ttl))
        await self.repository.add_quote(quote)
        return quote

    # ------------------------------------------------------------------ withdrawal
    async def _blocked_by_claim(self, shop_id: str) -> bool:
        """A claim is open on an order this shop was already credited for."""
        for order_id in await self.claims.list_open_order_ids():
            lines = await self.repository.list_entries(shop_id, limit=100, order_id=order_id)
            if any(line.idempotency_key.endswith(":seller-earning:v1") for line in lines):
                return True
        return False

    async def request_withdrawal(
        self, shop_id: str, actor_id: str, requested: int, idempotency_key: str, quote_id: str | None = None
    ) -> Withdrawal:
        shop = await self.wallet.ensure_owner(shop_id, actor_id)
        if quote_id is None:
            requested, fee, payout = await self._amounts(requested)
        else:
            quote = await self.repository.get_quote(quote_id)
            if quote is None or quote.shop_id != shop_id or quote.expires_at <= datetime.now(UTC):
                raise WithdrawalQuoteExpired("the quote is unknown or expired")
            if quote.requested_amount_minor != requested:
                raise WithdrawalQuoteMismatch("the amount does not match the confirmed quote")
            current_fee = (await self._amounts(requested))[1]
            if current_fee != quote.provider_fee_minor:  # DiddiPay changed its fee since the seller saw it
                raise WithdrawalFeeChanged(
                    "the fee changed, ask for a new quote",
                    details={"expected_fee_minor": quote.provider_fee_minor, "fee_minor": current_fee},
                )
            requested, fee, payout = quote.requested_amount_minor, quote.provider_fee_minor, quote.payout_amount_minor
        existing = await self.repository.get_withdrawal_by_key(idempotency_key)
        if existing is not None:
            self._same_request(existing, shop_id, actor_id, requested)
            return existing
        wallet = await self.repository.get_by_shop(shop_id)
        if wallet is None or not wallet.beneficiary:
            raise BeneficiaryNotConfigured("the shop has no mobile money number for withdrawals")
        if await self._blocked_by_claim(shop_id):
            raise WithdrawalBlockedByClaim("a claim is open on an order already credited to this shop")
        withdrawal = Withdrawal(
            shop_id, shop.owner_id, requested, fee, payout, dict(wallet.beneficiary), actor_id, idempotency_key
        )
        try:
            withdrawal, created = await self.repository.reserve_withdrawal(withdrawal)
        except InsufficientBalance as exc:
            raise InsufficientWalletBalance(
                "available balance is too low", details={"available_minor": exc.available}
            ) from exc
        if not created:
            self._same_request(withdrawal, shop_id, actor_id, requested)
            return withdrawal
        logger.info("wallet.withdrawal_reserved", extra={"withdrawal_id": withdrawal.id, "shop_id": shop_id})
        return await self._send(withdrawal)

    @staticmethod
    def _same_request(existing: Withdrawal, shop_id: str, actor_id: str, requested: int) -> None:
        if (existing.shop_id, existing.requested_by, existing.requested_amount_minor) != (shop_id, actor_id, requested):
            raise IdempotencyKeyReused("this key was already used for another request")

    @staticmethod
    def _payload(w: Withdrawal) -> dict[str, Any]:
        return {
            "business_reference": w.business_reference,
            "beneficiary_reference": w.shop_id,
            "beneficiary_destination": w.beneficiary,
            "amount": w.requested_amount_minor,  # gross: what leaves the wallet; DiddiPay takes its fee from it
            "expected_fee": w.provider_fee_minor,  # the fee the seller was shown
            "currency": w.currency,
            "metadata": {
                "owner_module": "diddishop",
                "operation": "seller_wallet_withdrawal",
                "withdrawal_id": w.id,
                "shop_id": w.shop_id,
                "requested_by": w.requested_by,
                "requested_amount": w.requested_amount_minor,
                "provider_fee": w.provider_fee_minor,
            },
        }

    def _next_check(self, attempt: int) -> datetime:
        return datetime.now(UTC) + timedelta(seconds=self.interval * min(2 ** max(0, attempt - 1), 16))

    async def _send(self, w: Withdrawal) -> Withdrawal:
        if self.gateway is None:
            return await self._park(w, "payout_gateway_not_configured")
        try:
            remote = await self.gateway.create_payout(self._payload(w), w.idempotency_key)
        except PayoutGatewayError as exc:
            status = exc.status_code
            if exc.code in FEE_REFUSALS:  # the fee moved after the quote: nothing was paid, the reserve goes back
                return await self._fail(w, FEE_REFUSALS[exc.code])
            if status < 500 and status not in RETRYABLE_CLIENT_ERRORS:
                return await self._fail(w, f"diddipay_refused_{status}")
            return await self._park(w, f"diddipay_http_{status}")
        except Exception as exc:  # unknown result: the reserve stays, a worker reads it back
            return await self._park(w, type(exc).__name__)
        return await self._apply_remote(w, remote, source="create", require_complete=False)

    async def _park(self, w: Withdrawal, reason: str) -> Withdrawal:
        w.status = WithdrawalStatus.PROCESSING
        w.failure_reason = reason
        w.updated_at = datetime.now(UTC)
        w.next_reconciliation_at = self._next_check(1)
        await self.repository.save_withdrawal(w)
        logger.warning("wallet.withdrawal_result_unknown", extra={"withdrawal_id": w.id, "reason": reason})
        return w

    async def _fail(self, w: Withdrawal, reason: str) -> Withdrawal:
        w.status = WithdrawalStatus.FAILED
        w.failure_reason = reason
        w.updated_at = datetime.now(UTC)
        w.next_reconciliation_at = None
        await self.repository.settle_withdrawal(w, succeeded=False)
        logger.error("wallet.withdrawal_refused", extra={"withdrawal_id": w.id, "reason": reason})
        return w

    async def get_withdrawal(self, shop_id: str, actor_id: str, withdrawal_id: str) -> Withdrawal:
        await self.wallet.ensure_owner(shop_id, actor_id)
        found = await self.repository.get_withdrawal(withdrawal_id)
        if found is None or found.shop_id != shop_id:
            raise WithdrawalNotFound("withdrawal not found")
        return found

    async def list_withdrawals(self, shop_id: str, actor_id: str, *, limit: int = 50, offset: int = 0):
        await self.wallet.ensure_owner(shop_id, actor_id)
        return await self.repository.list_withdrawals(shop_id, limit=limit, offset=offset)

    # ------------------------------------------------------------------ DiddiPay result
    @staticmethod
    def _validate(w: Withdrawal, remote: dict, *, require_complete: bool) -> None:
        checks = {
            "business_reference": (remote.get("business_reference"), w.business_reference),
            "beneficiary_reference": (remote.get("beneficiary_reference"), w.shop_id),
            "amount": (remote.get("amount"), w.requested_amount_minor),
            "currency": (remote.get("currency"), w.currency),
        }
        for field, (actual, expected) in checks.items():
            if actual is None:
                if require_complete:
                    raise PayoutCallbackInvalid(f"payout field missing: {field}")
            elif actual != expected:
                raise PayoutCallbackMismatch(f"payout field differs: {field}")
        metadata = remote.get("metadata")
        if require_complete and not isinstance(metadata, dict):
            raise PayoutCallbackInvalid("payout metadata missing")
        if isinstance(metadata, dict):
            expected_meta = {"owner_module": "diddishop", "withdrawal_id": w.id, "shop_id": w.shop_id}
            for field, expected in expected_meta.items():
                if metadata.get(field) != expected:
                    raise PayoutCallbackMismatch(f"payout metadata differs: {field}")

    async def _apply_remote(self, w: Withdrawal, remote: dict, *, source: str, require_complete: bool) -> Withdrawal:
        self._validate(w, remote, require_complete=require_complete)
        try:
            incoming = WithdrawalStatus(remote.get("status"))
        except ValueError as exc:
            raise PayoutCallbackInvalid("unknown payout status") from exc
        if w.status in FINAL_WITHDRAWAL_STATUSES:
            if incoming != w.status:
                raise PayoutCallbackMismatch("a final withdrawal cannot change status")
            return w  # replay: already settled
        w.status = incoming
        remote_id = remote.get("id") or remote.get("payout_id")
        w.remote_payout_id = str(remote_id) if remote_id else w.remote_payout_id
        # DiddiPay names it `failure_reason` (stable values: insufficient_funds, operator_refused, invalid_phone, ...).
        failed = incoming in {WithdrawalStatus.FAILED, WithdrawalStatus.DISPUTED}
        w.failure_reason = (remote.get("failure_reason") or remote.get("failure_code") or "payout_failed") if failed else None
        w.updated_at = datetime.now(UTC)
        if source == "reconciliation":
            w.last_reconciled_at = w.updated_at
        w.next_reconciliation_at = None if incoming in FINAL_WITHDRAWAL_STATUSES else self._next_check(max(1, w.reconciliation_attempts))
        if incoming in {WithdrawalStatus.SUCCEEDED, WithdrawalStatus.FAILED}:
            await self.repository.settle_withdrawal(w, succeeded=incoming == WithdrawalStatus.SUCCEEDED)
        else:
            await self.repository.save_withdrawal(w)
            if incoming == WithdrawalStatus.DISPUTED:
                logger.error("wallet.withdrawal_disputed", extra={"withdrawal_id": w.id})
        logger.info("wallet.withdrawal_status", extra={"withdrawal_id": w.id, "status": w.status.value, "source": source})
        return w

    async def handle_payout_event(self, event_type: str, data: dict) -> Withdrawal:
        """`payout.<status>` callback from DiddiPay (signature already checked by the route)."""
        status = data.get("status")
        if not isinstance(status, str) or event_type != f"payout.{status}":
            raise PayoutCallbackMismatch("event type and status disagree")
        withdrawal = None
        if data.get("payout_id"):
            withdrawal = await self.repository.get_withdrawal_by_remote_id(str(data["payout_id"]))
        if withdrawal is None and isinstance(data.get("business_reference"), str):
            withdrawal = await self.repository.get_withdrawal_by_business_reference(data["business_reference"])
        if withdrawal is None:
            raise WithdrawalNotReady("withdrawal not found")
        remote = {**data, "id": data.get("payout_id")}
        return await self._apply_remote(withdrawal, remote, source="callback", require_complete=True)

    # ------------------------------------------------------------------ reconciliation
    async def reconcile_due(self, limit: int = 50) -> int:
        """Read unfinished payouts back from DiddiPay. A payout DiddiPay never created is created now
        with the same idempotency key, so an answer lost in transit never strands the reserve."""
        if self.gateway is None:
            return 0
        done = 0
        for w in await self.repository.list_reconcilable(due_at=datetime.now(UTC), limit=limit):
            w.reconciliation_attempts += 1
            try:
                try:
                    if w.remote_payout_id:
                        remote = await self.gateway.get_payout(w.remote_payout_id)
                    else:
                        remote = await self.gateway.get_payout_by_business_reference(w.business_reference)
                except PayoutGatewayError as exc:
                    if exc.status_code != 404 or w.remote_payout_id:
                        raise
                    remote = await self.gateway.create_payout(self._payload(w), w.idempotency_key)
                await self._apply_remote(w, remote, source="reconciliation", require_complete=False)
                done += 1
            except PayoutGatewayError as exc:
                status = exc.status_code
                if status < 500 and status not in RETRYABLE_CLIENT_ERRORS and status != 404:
                    await self._fail(w, f"diddipay_refused_{status}")
                    done += 1
                    continue
                await self._retry_later(w, f"diddipay_http_{status}")
            except Exception as exc:
                await self._retry_later(w, type(exc).__name__)
        return done

    async def _retry_later(self, w: Withdrawal, reason: str) -> None:
        w.failure_reason = reason
        w.last_reconciled_at = datetime.now(UTC)
        w.updated_at = w.last_reconciled_at
        w.next_reconciliation_at = self._next_check(w.reconciliation_attempts)
        await self.repository.save_withdrawal(w)
        logger.warning("wallet.withdrawal_reconciliation_failed", extra={"withdrawal_id": w.id, "reason": reason})
