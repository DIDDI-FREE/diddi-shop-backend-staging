"""Where the facts waiting for DiddiRewards are kept: memory (development) and PostgreSQL."""

import json
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app_base.core.platform_models import RewardFactModel
from app_base.modules.rewards.domain.facts import RewardFactRecord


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

    async def queue_state(self) -> tuple[int, int, datetime | None]:
        waiting = [r.created_at for r in self.records.values() if r.status == "pending"]
        failed = sum(r.status == "failed" for r in self.records.values())
        return len(waiting), failed, min(waiting, default=None)

    async def purge_delivered(self, before: datetime) -> int:
        old = [k for k, r in self.records.items() if r.status == "delivered" and (r.delivered_at or before) < before]
        for key in old:
            del self.records[key]
        return len(old)


def _record(row: RewardFactModel) -> RewardFactRecord:
    return RewardFactRecord(
        fact_id=row.fact_id,
        payload=json.loads(row.payload),
        status=row.status,
        attempts=row.attempts,
        available_at=row.available_at,
        last_error=row.last_error,
        delivered_at=row.delivered_at,
        created_at=row.created_at,
    )


class SqlRewardFactStore:
    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self.factory = factory

    async def add(self, record: RewardFactRecord) -> bool:
        try:
            async with self.factory() as session, session.begin():
                session.add(RewardFactModel(
                    fact_id=record.fact_id,
                    payload=json.dumps(record.payload, separators=(",", ":"), default=str),
                    status=record.status,
                    attempts=record.attempts,
                    available_at=record.available_at,
                ))
        except IntegrityError:
            return False  # same fact_id already queued: counted once
        return True

    async def pending(self, limit: int = 100) -> list[RewardFactRecord]:
        async with self.factory() as session:
            result = await session.execute(
                select(RewardFactModel)
                .where(RewardFactModel.status == "pending", RewardFactModel.available_at <= datetime.now(UTC))
                .order_by(RewardFactModel.id)
                .limit(limit)
            )
            return [_record(row) for row in result.scalars()]

    async def _update(self, fact_id: str, **values) -> None:
        async with self.factory() as session, session.begin():
            await session.execute(update(RewardFactModel).where(RewardFactModel.fact_id == fact_id).values(**values))

    async def mark_delivered(self, fact_id: str) -> None:
        await self._update(fact_id, status="delivered", delivered_at=datetime.now(UTC), last_error=None)

    async def mark_retry(self, fact_id: str, error: str, attempts: int, available_at: datetime) -> None:
        await self._update(fact_id, attempts=attempts, last_error=error[:4000], available_at=available_at)

    async def mark_failed(self, fact_id: str, error: str, attempts: int) -> None:
        await self._update(fact_id, status="failed", attempts=attempts, last_error=error[:4000])

    async def queue_state(self) -> tuple[int, int, datetime | None]:
        async with self.factory() as session:
            rows = await session.execute(
                select(RewardFactModel.status, func.count(), func.min(RewardFactModel.created_at))
                .where(RewardFactModel.status.in_(["pending", "failed"]))
                .group_by(RewardFactModel.status)
            )
            found = {status: (count, oldest) for status, count, oldest in rows}
        waiting, oldest = found.get("pending", (0, None))
        return waiting, found.get("failed", (0, None))[0], oldest

    async def purge_delivered(self, before: datetime) -> int:
        async with self.factory() as session, session.begin():
            result = await session.execute(
                delete(RewardFactModel).where(
                    RewardFactModel.status == "delivered", RewardFactModel.delivered_at < before
                )
            )
            return result.rowcount or 0
