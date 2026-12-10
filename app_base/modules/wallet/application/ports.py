"""What the wallet needs from DiddiPay, as a port (the HTTP client lives in integrations/)."""

from typing import Protocol


class PayoutGatewayError(Exception):
    """DiddiPay answered a payout call with an error status."""

    def __init__(self, status_code: int, code: str | None = None) -> None:
        super().__init__(f"DiddiPay answered {status_code}" + (f" ({code})" if code else ""))
        self.status_code = status_code
        self.code = code  # DiddiPay's error code, for example PAYOUT_FEE_CHANGED


class PayoutGateway(Protocol):
    async def fee_quote(self, amount: int, currency: str) -> dict: ...
    async def create_payout(self, payload: dict, idempotency_key: str) -> dict: ...
    async def get_payout(self, payout_id: str) -> dict: ...
    async def get_payout_by_business_reference(self, business_reference: str) -> dict: ...


class RewardsActions(Protocol):
    """The two calls the wallet makes to DiddiRewards to pay a bonus (the HTTP client lives in integrations/)."""

    async def pending_actions(self) -> list[dict]: ...

    async def confirm_action(
        self, action_id: str, *, status: str, reference: str | None, reason: str | None, idempotency_key: str
    ) -> dict: ...
