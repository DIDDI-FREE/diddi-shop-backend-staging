from dataclasses import asdict

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import async_sessionmaker

from app_base.core.analytics_models import UsageEventRecord
from app_base.modules.analytics.domain.entities import UsageEvent


class InMemoryUsageEventRepository:
    def __init__(self) -> None:
        self.events: dict[str, UsageEvent] = {}

    async def add_many(self, events: list[UsageEvent]) -> int:
        new = [event for event in events if event.event_id not in self.events]
        for event in new:
            self.events[event.event_id] = event
        return len(new)


class SqlUsageEventRepository:
    def __init__(self, factory: async_sessionmaker) -> None:
        self.factory = factory

    async def add_many(self, events: list[UsageEvent]) -> int:
        if not events:
            return 0
        async with self.factory() as session, session.begin():
            insert = postgres_insert if session.bind.dialect.name == "postgresql" else sqlite_insert
            known = set((await session.execute(
                select(UsageEventRecord.event_id).where(UsageEventRecord.event_id.in_([e.event_id for e in events]))
            )).scalars())
            fresh = {e.event_id: e for e in events if e.event_id not in known}  # a batch may repeat an id
            if not fresh:
                return 0
            # Two requests may bring the same event at once: the unique key decides, nobody fails, and only the
            # rows really written are counted.
            written = await session.execute(
                insert(UsageEventRecord).values([asdict(e) for e in fresh.values()])
                .on_conflict_do_nothing(index_elements=["event_id"]).returning(UsageEventRecord.event_id)
            )
            return len(written.all())
