"""Pay a DiddiRewards bonus into the seller wallet (coord decisions D13/D14, protocol 068).

Rewards decides a bonus is owed and hands Shop an `action` (`credit_professional`). Shop writes ONE
ledger line `rewards_bonus` (idempotent on the action id), then confirms to Rewards with that line's id.
If the confirmation fails, the next answer returns the same action: the credit is not repeated, the
confirmation is. A bonus is withdrawable at once and is never taken back.
"""

import logging
from typing import Any

from app_base.modules.wallet.application.ports import RewardsActions
from app_base.modules.wallet.domain.entities import WalletEntry, WalletEntryType, WalletRepository

logger = logging.getLogger("diddi_shop.rewards_bonus")

ACTION_TYPE = "credit_professional"


def bonus_key(action_id: str) -> str:
    return f"diddishop:rewards-action:{action_id}"


class RewardsBonusService:
    def __init__(self, repository: WalletRepository, shops, rewards: RewardsActions) -> None:
        self.repository = repository
        self.shops = shops
        self.rewards = rewards

    async def handle_actions(self, actions: list[dict[str, Any]]) -> int:
        """Credit and confirm each action. Returns how many were confirmed `done`."""
        done = 0
        for action in actions:
            try:
                done += 1 if await self._one(action) else 0
            except Exception:
                logger.exception("rewards.bonus.failed", extra={"action": action.get("action_id")})
        return done

    async def process_pending(self) -> int:
        """Ask Rewards for the actions still open (a failed credit or confirmation is retried)."""
        return await self.handle_actions(await self.rewards.pending_actions())

    async def _one(self, action: dict[str, Any]) -> bool:
        if action.get("type") != ACTION_TYPE:
            logger.warning("rewards.action.unsupported", extra={"type": action.get("type")})
            return False
        action_id = str(action.get("action_id") or "")
        amount = action.get("amount_minor")
        if not action_id:
            return False
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0 or action.get("currency") != "XOF":
            return await self._refuse(action_id, "invalid_amount_or_currency")
        shop = await self._shop_of(str(action.get("professional_id") or ""))
        if shop is None:
            return await self._refuse(action_id, "no_shop_for_professional")
        name = str(action.get("offer_name") or "")[:160]
        entry = await self.repository.apply_entry(
            shop.id, shop.owner_id, WalletEntryType.REWARDS_BONUS, amount,
            idempotency_key=bonus_key(action_id), available_delta=amount,
            metadata={
                "rewards_action_id": action_id, "offer_id": action.get("offer_id"), "offer_name": name,
                "label": (f"Bonus DIDDI : {name}" if name else "Bonus DIDDI")[:200],
            },
        )
        if entry is None:  # credited by an earlier attempt: confirm with that same line
            entry = await self.repository.get_entry_by_key(bonus_key(action_id))
        assert entry is not None
        await self.rewards.confirm_action(
            action_id, status="done", reference=entry.id, reason=None, idempotency_key=f"diddishop:action-done:{action_id}"
        )
        logger.info("rewards.bonus.credited", extra={"action_id": action_id, "shop_id": shop.id, "amount": amount})
        return True

    async def _refuse(self, action_id: str, reason: str) -> bool:
        await self.rewards.confirm_action(
            action_id, status="failed", reference=None, reason=reason, idempotency_key=f"diddishop:action-failed:{action_id}:{reason}"
        )
        logger.error("rewards.bonus.refused", extra={"action_id": action_id, "reason": reason})
        return False

    async def _shop_of(self, professional_id: str):
        """The wallet that receives a bonus: the professional is the shop owner, who may have several shops.

        The one that earned most recently wins (that is where the money is moving); a shop that never
        earned is the fallback; an active shop is preferred over a suspended one.
        """
        if not professional_id:
            return None
        shops = await self.shops.list_for_owner(professional_id)
        if not shops:
            return None
        usable = [s for s in shops if getattr(s.status, "value", s.status) == "active"] or shops

        async def last_activity(shop) -> WalletEntry | None:
            lines = await self.repository.list_entries(shop.id, limit=1)
            return lines[0] if lines else None

        latest = [(await last_activity(s), s) for s in usable]
        earned = [(line, s) for line, s in latest if line is not None]
        if earned:
            return max(earned, key=lambda pair: pair[0].created_at)[1]
        return usable[0]
