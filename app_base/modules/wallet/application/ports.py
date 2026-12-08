"""What the wallet needs from DiddiPay, as a port (the HTTP client lives in integrations/)."""

from typing import Protocol


class PayoutGatewayError(Exception):
    """DiddiPay answered a payout call with an error status."""

    def __init__(self, status_code: int) -> None:
        super().__init__(f"DiddiPay answered {status_code}")
        self.status_code = status_code


class PayoutGateway(Protocol):
    async def create_payout(self, payload: dict, idempotency_key: str) -> dict: ...
    async def get_payout(self, payout_id: str) -> dict: ...
    async def get_payout_by_business_reference(self, business_reference: str) -> dict: ...
