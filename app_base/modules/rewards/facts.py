"""Facts reported to DiddiRewards (coord decision 2026-11-25, protocol 068).

Shop reports what happened to an order and never names a campaign, a referral or a bonus:
DiddiRewards decides what the fact is worth. A fact waits in a durable list until Rewards
accepts it; it is never dropped. Writing the fact is NOT in the order's transaction (the
store opens its own session, like the event outbox): the id is stable, so a replayed
delivery or transition writes the same fact once.
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx

from app_base.modules.orders.domain.entities import Order
from app_base.shared_kernel.money import ceil_xof

logger = logging.getLogger("diddi_shop.rewards_facts")

SERVICE = "diddishop"
SCHEMA_VERSION = 1
PAID_FLAG = "rewards_fact_paid"
# A 4xx other than these means the caller is wrong: never resend (protocol, section 3).
# 401/403 are a missing scope or token: fixed by configuration, so the fact must wait.
RETRYABLE_CLIENT_ERRORS = {401, 403, 408, 425, 429}


@dataclass
class RewardFactRecord:
    fact_id: str
    payload: dict[str, Any]
    status: str = "pending"  # pending | delivered | failed
    attempts: int = 0
    available_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_error: str | None = None
    delivered_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class RewardFactStore(Protocol):
    async def add(self, record: RewardFactRecord) -> bool: ...
    async def pending(self, limit: int = 100) -> list[RewardFactRecord]: ...
    async def mark_delivered(self, fact_id: str) -> None: ...
    async def mark_retry(self, fact_id: str, error: str, attempts: int, available_at: datetime) -> None: ...
    async def mark_failed(self, fact_id: str, error: str, attempts: int) -> None: ...
    async def purge_delivered(self, before: datetime) -> int: ...


class InMemoryRewardFactStore:
    def __init__(self) -> None:
        self.records: dict[str, RewardFactRecord] = {}

    async def add(self, record: RewardFactRecord) -> bool:
        if record.fact_id in self.records:
            return False
        self.records[record.fact_id] = record
        return True

    async def pending(self, limit: int = 100) -> list[RewardFactRecord]:
        now = datetime.now(UTC)
        due = [r for r in self.records.values() if r.status == "pending" and r.available_at <= now]
        return sorted(due, key=lambda r: r.created_at)[:limit]

    async def mark_delivered(self, fact_id: str) -> None:
        record = self.records[fact_id]
        record.status, record.delivered_at, record.last_error = "delivered", datetime.now(UTC), None

    async def mark_retry(self, fact_id: str, error: str, attempts: int, available_at: datetime) -> None:
        record = self.records[fact_id]
        record.attempts, record.last_error, record.available_at = attempts, error, available_at

    async def mark_failed(self, fact_id: str, error: str, attempts: int) -> None:
        record = self.records[fact_id]
        record.status, record.last_error, record.attempts = "failed", error, attempts

    async def purge_delivered(self, before: datetime) -> int:
        old = [k for k, r in self.records.items() if r.status == "delivered" and (r.delivered_at or before) < before]
        for key in old:
            del self.records[key]
        return len(old)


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


class RewardFactSender:
    """Sends queued facts. Rewards down, slow or missing a scope: retry later, never drop."""

    def __init__(self, store: RewardFactStore, adapter, *, retention_days: int = 14, batch: int = 50) -> None:
        self.store = store
        self.adapter = adapter
        self.retention = timedelta(days=retention_days)
        self.batch = batch

    async def run_once(self) -> int:
        sent = 0
        for record in await self.store.pending(self.batch):
            attempts = record.attempts + 1
            try:
                answer = await self.adapter.report_fact(record.payload, record.fact_id)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status < 500 and status not in RETRYABLE_CLIENT_ERRORS:
                    await self.store.mark_failed(record.fact_id, f"HTTP {status}", attempts)
                    logger.error("rewards.fact.refused", extra={"fact_id": record.fact_id, "status": status})
                    continue
                await self._retry(record, f"HTTP {status}", attempts)
                continue
            except Exception as exc:
                await self._retry(record, type(exc).__name__, attempts)
                continue
            await self.store.mark_delivered(record.fact_id)
            sent += 1
            for action in (answer or {}).get("actions") or []:
                # Shop has no professional wallet yet: the action stays pending at Rewards,
                # which returns it again. Never confirm what was not credited.
                logger.warning("rewards.action.not_handled", extra={"fact_id": record.fact_id, "action": action})
        await self.store.purge_delivered(datetime.now(UTC) - self.retention)
        return sent

    async def _retry(self, record: RewardFactRecord, error: str, attempts: int) -> None:
        delay = min(300, 5 * 2 ** min(attempts - 1, 6))
        await self.store.mark_retry(record.fact_id, error, attempts, datetime.now(UTC) + timedelta(seconds=delay))
        logger.warning("rewards.fact.retry", extra={"fact_id": record.fact_id, "attempts": attempts, "error": error})
