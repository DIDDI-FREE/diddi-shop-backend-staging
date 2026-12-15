"""What a buyer may read: one entitlement per digital product bought, frozen at the version purchased."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol


class EntitlementStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"  # the purchase was fully refunded


@dataclass
class Entitlement:
    id: str
    order_id: str
    product_id: str
    shop_id: str
    buyer_id: str
    document_file_id: str  # never sent to a client
    document_pages: int
    document_sha256: str
    status: EntitlementStatus = EntitlementStatus.ACTIVE
    granted_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    revoked_at: datetime | None = None
    first_read_at: datetime | None = None
    pages_read: int = 0

    def __post_init__(self) -> None:
        self.status = EntitlementStatus(self.status)


class EntitlementRepository(Protocol):
    async def add(self, entitlement: Entitlement) -> bool:
        """False when this order already gave access to this product."""
        ...

    async def owns(self, buyer_id: str, product_id: str) -> bool:
        """The buyer holds an active entitlement for this product."""
        ...

    async def get(self, entitlement_id: str) -> Entitlement | None: ...

    async def list_for_buyer(self, buyer_id: str) -> list[Entitlement]: ...

    async def list_for_order(self, order_id: str) -> list[Entitlement]: ...

    async def revoke_for_order(self, order_id: str) -> int:
        """End the access this order gave (a full refund). Returns how many were revoked."""
        ...

    async def record_read(self, entitlement_id: str) -> None:
        """Note that a page was served: first reading date, and a count the support can see."""
        ...

    async def order_ids_awaiting_access(self, limit: int) -> list[str]:
        """Delivered digital orders that have no entitlement yet (a crash between delivery and grant)."""
        ...
