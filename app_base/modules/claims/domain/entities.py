from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class ClaimStatus(StrEnum):
    OPEN = "open"
    DECIDED = "decided"


class ClaimDecision(StrEnum):
    BUYER = "buyer"
    SELLER = "seller"
    PARTIAL = "partial"
    REJECTED = "rejected"


@dataclass
class Claim:
    id: str
    order_id: str
    customer_id: str
    reason: str
    opened_at: datetime
    status: ClaimStatus = ClaimStatus.OPEN
    decision: ClaimDecision | None = None
    amount_to_refund: int = 0
    decided_at: datetime | None = None
    reason_code: str = "other"
    evidence_file_ids: list[str] = field(default_factory=list)
    delivered_at: datetime | None = None
    claim_deadline: datetime | None = None
    refund_status: str = "not_requested"
    refund_method: str | None = None
    refund_reference_masked: str | None = None
    refunded_at: datetime | None = None

    def __post_init__(self) -> None:
        # JSON stores strings; every loaded aggregate must recover its enums and dates (ticket 581).
        self.status = ClaimStatus(self.status)
        if self.decision is not None:
            self.decision = ClaimDecision(self.decision)
        for name in ("opened_at", "decided_at", "delivered_at", "claim_deadline", "refunded_at"):
            value = getattr(self, name)
            if isinstance(value, str):
                setattr(self, name, datetime.fromisoformat(value))


class ClaimRepository:
    async def save(self, claim: Claim) -> None:
        raise NotImplementedError

    async def get(self, claim_id: str) -> Claim | None:
        raise NotImplementedError

    async def get_open_for_order(self, order_id: str) -> Claim | None:
        raise NotImplementedError

    async def get_for_order(self, order_id: str) -> Claim | None:
        raise NotImplementedError

    async def list_open_order_ids(self) -> list[str]:
        raise NotImplementedError
