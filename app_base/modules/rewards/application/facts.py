"""Facts reported to DiddiRewards (coord decision 2026-11-25, protocol 068).

Shop reports what happened to an order and never names a campaign, a referral or a bonus:
DiddiRewards decides what the fact is worth. A fact waits in a durable list until Rewards
accepts it; it is never dropped. Writing the fact is NOT in the order's transaction (the
store opens its own session, like the event outbox): the id is stable, so a replayed
delivery or transition writes the same fact once.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from app_base.modules.orders.domain.entities import Order
from app_base.modules.rewards.application.ports import RewardsServiceError
from app_base.modules.rewards.domain.facts import RewardFactRecord, RewardFactStore
from app_base.shared_kernel.money import ceil_xof

logger = logging.getLogger("diddi_shop.rewards_facts")

SERVICE = "diddishop"
SCHEMA_VERSION = "1"  # text, not a number: Rewards answers 422 otherwise (facts protocol)
PAID_FLAG = "rewards_fact_paid"
# A 4xx other than these means the caller is wrong: never resend (protocol, section 3).
# 401/403 are a missing scope or token: fixed by configuration, so the fact must wait.
RETRYABLE_CLIENT_ERRORS = {401, 403, 408, 425, 429}


class RewardFactReporter:
    """Builds the three facts of protocol version 1 from an order and queues them."""

    def __init__(self, store: RewardFactStore, shops=None) -> None:
        self.store = store
        self.shops = shops

    async def report_paid(self, order: Order) -> None:
        """The order is delivered and its money was received online. Marks the order as reported."""
        if order.metadata.get(PAID_FLAG):
            return
        customer_id = self._customer_id(order)
        if customer_id is None:
            return
        discount = ceil_xof(order.metadata.get("rewards_discount_minor") or 0)
        payload = self._common("order.paid", order, customer_id) | {
            "amount_minor": ceil_xof(order.total_minor) + discount,
            "currency": order.currency,
            "discount_minor": discount,
            "payment_method": "online",
            "professional_id": await self._professional_id(order),
            "parent": None,
        }
        reservation = (order.metadata.get("rewards") or {}).get("reservation_id")
        if reservation:
            payload["rewards_reservation_id"] = str(reservation)
        await self._enqueue(payload)
        order.metadata[PAID_FLAG] = True

    async def report_refunded(self, order: Order, amount_minor: int, *, full: bool, refund_id: str | None) -> None:
        """Only for an order Rewards already counted: a refund of an unreported order changes nothing."""
        if not order.metadata.get(PAID_FLAG):
            return
        customer_id = self._customer_id(order)
        if customer_id is None:
            return
        payload = self._common("order.refunded", order, customer_id) | {
            "refunded_amount_minor": ceil_xof(amount_minor),
            "currency": order.currency,
            "full": full,
        }
        if not full:
            payload["fact_id"] = f"{payload['fact_id']}:{refund_id or ceil_xof(amount_minor)}"
        await self._enqueue(payload)

    async def report_cancelled(self, order: Order) -> None:
        """An order cancelled before it was paid."""
        customer_id = self._customer_id(order)
        if customer_id is None:
            return
        await self._enqueue(self._common("order.cancelled", order, customer_id))

    @staticmethod
    def _common(fact_type: str, order: Order, customer_id: str) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "fact_id": f"{SERVICE}:{fact_type}:{order.id}",
            "type": fact_type,
            "order_id": order.id,
            "customer_id": customer_id,
            "occurred_at": datetime.now(UTC).isoformat(),
        }

    @staticmethod
    def _customer_id(order: Order) -> str | None:
        customer = (order.metadata.get("delivery_request") or {}).get("customer_user_id")
        if not customer:
            logger.warning("Rewards fact skipped: order has no customer id", extra={"order_id": order.id})
            return None
        return str(customer)

    async def _professional_id(self, order: Order) -> str | None:
        if self.shops is None:
            return None
        shop = await self.shops.get(order.shop_id)
        return shop.owner_id if shop is not None else None

    async def _enqueue(self, payload: dict[str, Any]) -> None:
        await self.store.add(RewardFactRecord(payload["fact_id"], payload))


def describe_failure(exc: BaseException) -> str:
    """What to store as the reason: the exception, its message, and the chain of causes (type and HTTP status only).

    The bare class name ("RuntimeError") hid that Shop could not get a DiddiFreeID token for Rewards. Causes are
    reduced to a type and a status so that no URL or body ends up in the table.
    """
    text = type(exc).__name__ + (f": {exc}" if str(exc) else "")
    causes = []
    cause = exc.__cause__ or exc.__context__
    while cause is not None and len(causes) < 3:
        status = getattr(getattr(cause, "response", None), "status_code", None)
        causes.append(type(cause).__name__ + (f" {status}" if status else ""))
        cause = cause.__cause__ or cause.__context__
    if causes:
        text += " <- " + " <- ".join(causes)
    return text[:500]


class RewardFactSender:
    """Sends queued facts. Rewards down, slow or missing a scope: retry later, never drop."""

    def __init__(
        self, store: RewardFactStore, adapter, *, retention_days: int = 14, batch: int = 50, actions_handler=None
    ) -> None:
        self.store = store
        self.adapter = adapter
        self.actions_handler = actions_handler  # async callable: credits and confirms what Rewards asks
        self.retention = timedelta(days=retention_days)
        self.batch = batch

    async def run_once(self) -> int:
        sent = 0
        for record in await self.store.pending(self.batch):
            attempts = record.attempts + 1
            try:
                answer = await self.adapter.report_fact(record.payload, record.fact_id)
            except RewardsServiceError as exc:
                status = exc.status_code
                if status < 500 and status not in RETRYABLE_CLIENT_ERRORS:
                    await self.store.mark_failed(record.fact_id, f"HTTP {status}", attempts)
                    logger.error("rewards.fact.refused", extra={"fact_id": record.fact_id, "status": status})
                    continue
                await self._retry(record, f"HTTP {status}", attempts)
                continue
            except Exception as exc:
                await self._retry(record, describe_failure(exc), attempts)
                continue
            await self.store.mark_delivered(record.fact_id)
            sent += 1
            actions = (answer or {}).get("actions") or []
            if actions:
                await self._hand_over(record.fact_id, actions)
        await self.store.purge_delivered(datetime.now(UTC) - self.retention)
        return sent

    async def _hand_over(self, fact_id: str, actions: list[dict]) -> None:
        """The fact is delivered either way: a failed credit comes back in Rewards' next answer."""
        if self.actions_handler is None:
            logger.warning("rewards.action.not_handled", extra={"fact_id": fact_id, "count": len(actions)})
            return
        try:
            await self.actions_handler(actions)
        except Exception:
            logger.exception("rewards.action.handler_failed", extra={"fact_id": fact_id})

    async def _retry(self, record: RewardFactRecord, error: str, attempts: int) -> None:
        delay = min(300, 5 * 2 ** min(attempts - 1, 6))
        await self.store.mark_retry(record.fact_id, error, attempts, datetime.now(UTC) + timedelta(seconds=delay))
        logger.warning("rewards.fact.retry", extra={"fact_id": record.fact_id, "attempts": attempts, "error": error})
