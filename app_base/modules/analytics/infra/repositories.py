from dataclasses import asdict
from datetime import date, datetime

from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import async_sessionmaker

from app_base.core.analytics_models import ProductDayTotalsRecord, UsageEventRecord
from app_base.modules.analytics.domain.entities import ORDER_PLACED, ProductDayTotals, UsageEvent


_COUNTED = {  # event type -> the total it adds to
    "product_impression": "impressions",
    "product_click": "clicks",
    "product_view": "views",
    "cart_add": "cart_adds",
    "checkout_start": "checkout_starts",
    ORDER_PLACED: "orders_placed",
}


def _count(day: date, events: list[UsageEvent]) -> list[ProductDayTotals]:
    """The same counting as `SqlUsageEventRepository.day_totals`, for the tests and the development mode."""
    totals: dict[str, dict] = {}
    for event in events:
        if event.product_id is None or event.type not in _COUNTED:
            continue
        row = totals.setdefault(event.product_id, {"shop_id": event.shop_id})
        row[_COUNTED[event.type]] = row.get(_COUNTED[event.type], 0) + 1
        if event.type == ORDER_PLACED:
            row["units_ordered"] = row.get("units_ordered", 0) + (event.quantity or 0)
    return [ProductDayTotals(day=day, product_id=pid, **fields) for pid, fields in totals.items()]


class InMemoryUsageEventRepository:
    def __init__(self) -> None:
        self.events: dict[str, UsageEvent] = {}
        self.totals: dict[date, list[ProductDayTotals]] = {}

    async def day_totals(self, start: datetime, end: datetime) -> list[ProductDayTotals]:
        return _count(start.date(), [e for e in self.events.values() if start <= e.occurred_at < end])

    async def replace_day_totals(self, day: date, totals: list[ProductDayTotals]) -> None:
        self.totals[day] = list(totals)

    async def purge_received_before(self, cutoff: datetime) -> int:
        old = [key for key, event in self.events.items() if event.received_at < cutoff]
        for key in old:
            del self.events[key]
        return len(old)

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

    async def day_totals(self, start: datetime, end: datetime) -> list[ProductDayTotals]:
        def count(event_type: str):
            return func.coalesce(func.sum(case((UsageEventRecord.type == event_type, 1), else_=0)), 0)

        async with self.factory() as session:
            rows = (await session.execute(
                select(
                    UsageEventRecord.product_id, func.max(UsageEventRecord.shop_id),
                    count("product_impression"), count("product_click"), count("product_view"), count("cart_add"),
                    count("checkout_start"), count(ORDER_PLACED),
                    func.coalesce(func.sum(case(
                        (UsageEventRecord.type == ORDER_PLACED, func.coalesce(UsageEventRecord.quantity, 0)), else_=0
                    )), 0),
                )
                .where(UsageEventRecord.occurred_at >= start, UsageEventRecord.occurred_at < end,
                       UsageEventRecord.product_id.is_not(None), UsageEventRecord.type.in_(list(_COUNTED)))
                .group_by(UsageEventRecord.product_id)
            )).all()
        return [ProductDayTotals(start.date(), row[0], row[1], *(int(n) for n in row[2:])) for row in rows]

    async def replace_day_totals(self, day: date, totals: list[ProductDayTotals]) -> None:
        async with self.factory() as session, session.begin():
            await session.execute(delete(ProductDayTotalsRecord).where(ProductDayTotalsRecord.day == day))
            if totals:
                session.add_all(ProductDayTotalsRecord(**asdict(t)) for t in totals)

    async def purge_received_before(self, cutoff: datetime) -> int:
        async with self.factory() as session, session.begin():
            result = await session.execute(delete(UsageEventRecord).where(UsageEventRecord.received_at < cutoff))
            return result.rowcount or 0
