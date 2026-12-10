import httpx

from app_base.integrations.diddipay import DiddiPayAdapter
from app_base.integrations.diddisend import DiddiSendAdapter
from app_base.shared_kernel.contracts.payments import PaymentIntentCommand, require_customer_phone


class DiddiPayPaymentIntentPort:
    def __init__(self, adapter: DiddiPayAdapter):
        self.adapter = adapter

    async def cancel_unpaid(self, payment_intent_id: str, idempotency_key: str) -> str:
        try:
            await self.adapter.cancel_payment_intent(payment_intent_id, idempotency_key)
            return "cancelled"
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 404:
                return "gone"
            if status != 409:
                raise
        # 409: DiddiPay refuses (already paid, failed, cancelled, or the customer is approving).
        intent = await self.adapter.get_payment_intent(payment_intent_id)
        state = str(intent.get("status", "")).lower()
        if state in {"cancelled", "failed"}:
            return state
        if state in {"succeeded", "partially_refunded", "refunded"}:
            return "paid"
        return "busy"

    async def create(self, checkout_id: str, amount_minor: int, idempotency_key: str) -> dict:
        # Legacy callers must not silently create a mobile-money intent without a phone.
        return await self.create_with_options(checkout_id, amount_minor, idempotency_key)

    async def create_with_options(
        self,
        checkout_id: str,
        amount_minor: int,
        idempotency_key: str,
        *,
        payment_method: str = "wave",
        return_url: str | None = None,
        return_target: str | None = None,
        customer_phone: str | None = None,
    ) -> dict:
        return await self.adapter.create_payment_intent(PaymentIntentCommand(
            checkout_id=checkout_id,
            business_reference=f"diddishop:checkout:{checkout_id}",
            amount_minor=amount_minor,
            idempotency_key=idempotency_key,
            payment_method=payment_method,
            return_url=return_url,
            return_target=return_target,
            customer_phone=require_customer_phone(customer_phone),
        ))


class DiddiSendDeliveryQuotePort:
    def __init__(self, adapter: DiddiSendAdapter):
        self.adapter = adapter

    async def quote(self, shop_id: str, lines: list[dict], delivery_context: dict | None = None) -> int:
        serializable = [
            {
                "product_id": line["product"].id,
                "quantity": line["quantity"],
                "declared_value": line.get("declared_value", line["product"].price_minor * line["quantity"]),
            }
            for line in lines
        ]
        return await self.adapter.quote(shop_id, serializable, delivery_context)
