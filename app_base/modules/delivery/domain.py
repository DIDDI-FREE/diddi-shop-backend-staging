from dataclasses import dataclass
from enum import StrEnum


class DeliveryStatus(StrEnum):
    REQUESTED = "requested"
    ASSIGNED = "assigned"
    PICKED_UP = "picked_up"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    FAILED = "failed"
    RETURNED = "returned"
    CANCELLED = "cancelled"
    NO_COURIER_FOUND = "no_courier_found"


@dataclass
class DeliveryProjection:
    id: str
    order_id: str
    status: DeliveryStatus
    proof_ref: str | None = None
    tracking: dict | None = None
    courier: dict | None = None
    dropoff_code: str | None = None
    position: dict | None = None
    eta_minutes: int | None = None

    def __post_init__(self) -> None:
        self.status = DeliveryStatus(self.status)
