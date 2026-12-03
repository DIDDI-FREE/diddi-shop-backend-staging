from dataclasses import dataclass

from app_base.shared_kernel.events.outbox import OutboxMessage, append_outbox, new_outbox_message
from app_base.modules.checkout.application.ports import (
    CheckoutPaymentPort,
    CheckoutPricingPort,
    CheckoutRewardsPort,
)
from app_base.shared_kernel.money import ceil_xof


@dataclass
class CheckoutService:
    pricing: CheckoutPricingPort
    payment: CheckoutPaymentPort
    rewards: CheckoutRewardsPort | None
    outbox: list[OutboxMessage]

    async def validate(self, cart_id: str, customer_id: str, idempotency_key: str) -> dict:
        priced = await self.pricing.price(cart_id, customer_id)
        campaign_id = priced.get("rewards_campaign_id")
        reward = (
            await self.rewards.quote_and_reserve(
                customer_id,
                campaign_id,
                ceil_xof(priced["total_minor"]),
                f"diddishop:benefit-reservation:{cart_id}:1",
            )
            if self.rewards and campaign_id
            else None
        )
        payment = await self.payment.create_payment({"pricing": priced, "reward": reward}, idempotency_key)
        checkout_id = payment["checkout_id"]
        await append_outbox(self.outbox, new_outbox_message(
            "checkout.created", "checkout", checkout_id,
            {"checkout_id": checkout_id, "customer_id": customer_id, "cart_id": cart_id},
        ))
        return {"checkout_id": checkout_id, "payment": payment, "reward": reward}
