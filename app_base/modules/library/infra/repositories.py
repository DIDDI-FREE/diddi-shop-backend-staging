from datetime import UTC, datetime

from sqlalchemy import exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app_base.core.business_models import OrderRecord
from app_base.core.library_models import EntitlementRecord
from app_base.modules.library.domain.entities import Entitlement, EntitlementStatus


class InMemoryEntitlementRepository:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], Entitlement] = {}

    async def add(self, entitlement: Entitlement) -> bool:
        key = (entitlement.order_id, entitlement.product_id)
        if key in self.items:
            return False
        self.items[key] = entitlement
        return True

    async def owns(self, buyer_id: str, product_id: str) -> bool:
        return any(
            e.buyer_id == buyer_id and e.product_id == product_id and e.status == EntitlementStatus.ACTIVE
            for e in self.items.values()
        )

    async def get(self, entitlement_id: str) -> Entitlement | None:
        return next((e for e in self.items.values() if e.id == entitlement_id), None)

    async def list_for_buyer(self, buyer_id: str) -> list[Entitlement]:
        return [e for e in self.items.values() if e.buyer_id == buyer_id]

    async def list_for_order(self, order_id: str) -> list[Entitlement]:
        return [e for e in self.items.values() if e.order_id == order_id]

    async def revoke_for_order(self, order_id: str) -> int:
        active = [e for e in await self.list_for_order(order_id) if e.status == EntitlementStatus.ACTIVE]
        for entitlement in active:
            entitlement.status, entitlement.revoked_at = EntitlementStatus.REVOKED, datetime.now(UTC)
        return len(active)

    async def record_read(self, entitlement_id: str) -> None:
        entitlement = await self.get(entitlement_id)
        if entitlement is not None:
            entitlement.first_read_at = entitlement.first_read_at or datetime.now(UTC)
            entitlement.pages_read += 1

    async def order_ids_awaiting_access(self, limit: int) -> list[str]:
        return []  # only the database knows which delivered orders lack access


def _entitlement(row: EntitlementRecord) -> Entitlement:
    return Entitlement(
        id=row.id, order_id=row.order_id, product_id=row.product_id, shop_id=row.shop_id, buyer_id=row.buyer_id,
        document_file_id=row.document_file_id, document_pages=row.document_pages,
        document_sha256=row.document_sha256, status=row.status, granted_at=row.granted_at,
        revoked_at=row.revoked_at, first_read_at=row.first_read_at, pages_read=row.pages_read,
    )


class SqlEntitlementRepository:
    def __init__(self, factory: async_sessionmaker) -> None:
        self.factory = factory

    async def add(self, entitlement: Entitlement) -> bool:
        try:
            async with self.factory() as session, session.begin():
                session.add(EntitlementRecord(
                    id=entitlement.id, order_id=entitlement.order_id, product_id=entitlement.product_id,
                    shop_id=entitlement.shop_id, buyer_id=entitlement.buyer_id,
                    document_file_id=entitlement.document_file_id, document_pages=entitlement.document_pages,
                    document_sha256=entitlement.document_sha256, status=entitlement.status.value,
                    granted_at=entitlement.granted_at,
                ))
        except IntegrityError:
            return False
        return True

    async def owns(self, buyer_id: str, product_id: str) -> bool:
        async with self.factory() as session:
            result = await session.execute(select(exists().where(
                EntitlementRecord.buyer_id == buyer_id,
                EntitlementRecord.product_id == product_id,
                EntitlementRecord.status == EntitlementStatus.ACTIVE.value,
            )))
            return bool(result.scalar())

    async def get(self, entitlement_id: str) -> Entitlement | None:
        async with self.factory() as session:
            row = await session.get(EntitlementRecord, entitlement_id)
            return _entitlement(row) if row else None

    async def list_for_order(self, order_id: str) -> list[Entitlement]:
        async with self.factory() as session:
            result = await session.execute(select(EntitlementRecord).where(EntitlementRecord.order_id == order_id))
            return [_entitlement(row) for row in result.scalars()]

    async def revoke_for_order(self, order_id: str) -> int:
        async with self.factory() as session, session.begin():
            result = await session.execute(
                update(EntitlementRecord)
                .where(EntitlementRecord.order_id == order_id, EntitlementRecord.status == EntitlementStatus.ACTIVE.value)
                .values(status=EntitlementStatus.REVOKED.value, revoked_at=datetime.now(UTC))
            )
            return result.rowcount or 0

    async def record_read(self, entitlement_id: str) -> None:
        async with self.factory() as session, session.begin():
            await session.execute(
                update(EntitlementRecord).where(EntitlementRecord.id == entitlement_id).values(
                    first_read_at=func.coalesce(EntitlementRecord.first_read_at, datetime.now(UTC)),
                    pages_read=EntitlementRecord.pages_read + 1,
                )
            )

    async def list_for_buyer(self, buyer_id: str) -> list[Entitlement]:
        async with self.factory() as session:
            result = await session.execute(
                select(EntitlementRecord).where(EntitlementRecord.buyer_id == buyer_id)
                .order_by(EntitlementRecord.granted_at.desc())
            )
            return [_entitlement(row) for row in result.scalars()]

    async def order_ids_awaiting_access(self, limit: int) -> list[str]:
        async with self.factory() as session:
            result = await session.execute(
                select(OrderRecord.id)
                .where(
                    OrderRecord.kind == "digital",
                    OrderRecord.fulfillment_status == "DELIVERED",
                    ~exists().where(EntitlementRecord.order_id == OrderRecord.id),
                )
                .limit(limit)
            )
            return list(result.scalars())
