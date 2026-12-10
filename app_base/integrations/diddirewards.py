from app_base.integrations.base import ServiceAdapter
from app_base.modules.rewards.application.ports import RewardsServiceError
from app_base.shared_kernel.contracts.rewards import RewardQuote, RewardReservation
from app_base.shared_kernel.money import normalize_money_tree


class DiddiRewardsAdapter(ServiceAdapter):
    _shop_prefix = "/internal/v1/rewards/integrations/diddishop"

    async def report_fact(self, fact: dict, fact_id: str) -> dict:
        """Report one fact (protocol 068). The same `fact_id` sent twice counts once."""
        response = await self.request(
            "POST",
            f"{self._shop_prefix}/facts",
            headers={"Idempotency-Key": fact_id},
            json=fact,
        )
        if response.status_code >= 400:
            raise RewardsServiceError(response.status_code)
        return response.json()

    async def pending_actions(self) -> list[dict]:
        """What Shop must still do for Rewards (wallet credits), to retry after a failure."""
        response = await self.request("GET", f"{self._shop_prefix}/actions", params={"status": "pending"})
        if response.status_code >= 400:
            raise RewardsServiceError(response.status_code)
        return response.json().get("actions", [])

    async def confirm_action(
        self, action_id: str, *, status: str, reference: str | None, reason: str | None, idempotency_key: str
    ) -> dict:
        """Tell Rewards the wallet line was written (`done`, with its id) or could not be (`failed`)."""
        body = {"status": status, **({"reference": reference} if reference else {}), **({"reason": reason} if reason else {})}
        response = await self.request(
            "POST", f"{self._shop_prefix}/actions/{action_id}/done",
            headers={"Idempotency-Key": idempotency_key}, json=body,
        )
        if response.status_code >= 400:
            raise RewardsServiceError(response.status_code)
        return response.json()

    async def quote(self, payload: dict) -> RewardQuote:
        response = await self.request("POST", f"{self._shop_prefix}/benefits/quote", json=normalize_money_tree(payload))
        response.raise_for_status()
        return RewardQuote.model_validate(response.json())

    async def reserve(self, payload: dict, idempotency_key: str) -> RewardReservation:
        response = await self.request(
            "POST",
            f"{self._shop_prefix}/benefits/reserve",
            headers={"Idempotency-Key": idempotency_key},
            json=normalize_money_tree(payload),
        )
        response.raise_for_status()
        return RewardReservation.model_validate(response.json())

    async def confirm(self, payload: dict, idempotency_key: str) -> dict:
        response = await self.request(
            "POST",
            f"{self._shop_prefix}/benefits/confirm",
            headers={"Idempotency-Key": idempotency_key},
            json=normalize_money_tree(payload),
        )
        response.raise_for_status()
        return response.json()

    async def consume(self, payload: dict, idempotency_key: str) -> dict:
        """Compatibility alias for the Rewards 'confirm' operation."""
        return await self.confirm(payload, idempotency_key)

    async def release(self, reservation_id: str, idempotency_key: str) -> dict:
        response = await self.request(
            "POST",
            f"{self._shop_prefix}/benefits/reservations/{reservation_id}/release",
            headers={"Idempotency-Key": idempotency_key},
        )
        response.raise_for_status()
        return response.json()

    async def correct(self, payload: dict, idempotency_key: str) -> dict:
        response = await self.request(
            "POST",
            f"{self._shop_prefix}/benefits/correct",
            headers={"Idempotency-Key": idempotency_key},
            json=normalize_money_tree(payload),
        )
        response.raise_for_status()
        return response.json()
