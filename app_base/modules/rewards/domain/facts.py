"""A fact waiting to be reported to DiddiRewards, and where it waits."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol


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
    async def queue_state(self) -> tuple[int, int, datetime | None]:
        """(waiting, refused for good, creation date of the oldest waiting)."""
        ...
