from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol


class ShopStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


@dataclass
class Shop:
    id: str
    owner_id: str
    name: str
    pickup_address: str
    pickup_latitude: float
    pickup_longitude: float
    status: ShopStatus = ShopStatus.ACTIVE
    # What a visitor may see. The pickup address, its coordinates and the owner stay private.
    description: str = ""
    city: str = ""
    logo_file_id: str | None = None
    pending_logo_file_ids: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.status = ShopStatus(self.status)


class ShopRepository(Protocol):
    async def save(self, shop: Shop) -> None: ...
    async def get(self, shop_id: str) -> Shop | None: ...
    async def list_for_owner(self, owner_id: str) -> list[Shop]: ...
    async def list_all(self, query: str | None, status: str | None, limit: int, offset: int) -> list[Shop]: ...
