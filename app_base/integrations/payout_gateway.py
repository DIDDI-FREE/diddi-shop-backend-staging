"""DiddiPay payouts as the port the seller wallet expects."""

import httpx

from app_base.integrations.diddipay import DiddiPayAdapter
from app_base.modules.wallet.application.ports import PayoutGatewayError


class DiddiPayPayoutGateway:
    """Turns an HTTP error status into `PayoutGatewayError`; timeouts and network errors pass through."""

    def __init__(self, adapter: DiddiPayAdapter) -> None:
        self.adapter = adapter

    @staticmethod
    def _raise(exc: httpx.HTTPStatusError) -> PayoutGatewayError:
        code = None
        try:
            body = exc.response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            error = body.get("error")
            candidate = error.get("code") if isinstance(error, dict) else (error or body.get("code"))
            code = candidate if isinstance(candidate, str) else None
        return PayoutGatewayError(exc.response.status_code, code)

    async def fee_quote(self, amount: int, currency: str) -> dict:
        try:
            return await self.adapter.payout_fee_quote(amount, currency)
        except httpx.HTTPStatusError as exc:
            raise self._raise(exc) from exc

    async def create_payout(self, payload: dict, idempotency_key: str) -> dict:
        try:
            return await self.adapter.create_payout(payload, idempotency_key)
        except httpx.HTTPStatusError as exc:
            raise self._raise(exc) from exc

    async def get_payout(self, payout_id: str) -> dict:
        try:
            return await self.adapter.get_payout(payout_id)
        except httpx.HTTPStatusError as exc:
            raise self._raise(exc) from exc

    async def get_payout_by_business_reference(self, business_reference: str) -> dict:
        try:
            return await self.adapter.get_payout_by_business_reference(business_reference)
        except httpx.HTTPStatusError as exc:
            raise self._raise(exc) from exc
