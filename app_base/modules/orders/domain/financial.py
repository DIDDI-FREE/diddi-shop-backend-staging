"""Financial snapshot of an order, frozen when the order is created.

What the seller earns is decided once, at creation, from the commission in force that day. It is
never recomputed: a later change of the commission setting touches new orders only.

- The commission is taken on the items only. The delivery fee goes to DiddiSend, not to the seller.
- A Rewards discount is financed by Diddi: it is not deducted from the seller's share.
- The commission is rounded up to a whole franc, so the seller's share is rounded down and Shop
  never promises a franc it does not have.
"""

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

from app_base.core.errors import ConflictError
from app_base.modules.orders.domain.entities import Order

SNAPSHOT_VERSION = 1
BPS_DENOMINATOR = 10_000


@dataclass(frozen=True)
class FinancialSnapshot:
    version: int
    currency: str
    items_total_minor: int
    delivery_fee_minor: int
    discount_minor: int
    commission_bps: int
    commission_minor: int
    seller_net_minor: int
    sha256: str
    backfilled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FinancialSnapshot":
        return cls(**{key: data[key] for key in cls.__dataclass_fields__ if key in data})


def _digest(fields: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def build_financial_snapshot(
    *,
    items_total_minor: int,
    delivery_fee_minor: int,
    discount_minor: int,
    commission_bps: int,
    currency: str = "XOF",
    backfilled: bool = False,
) -> FinancialSnapshot:
    if items_total_minor < 0 or delivery_fee_minor < 0 or discount_minor < 0:
        raise ValueError("snapshot amounts must be non-negative")
    if not 0 <= commission_bps <= BPS_DENOMINATOR:
        raise ValueError("commission_bps must be between 0 and 10000")
    commission = -(-items_total_minor * commission_bps // BPS_DENOMINATOR)  # integer ceiling
    fields = {
        "version": SNAPSHOT_VERSION,
        "currency": currency,
        "items_total_minor": items_total_minor,
        "delivery_fee_minor": delivery_fee_minor,
        "discount_minor": discount_minor,
        "commission_bps": commission_bps,
        "commission_minor": commission,
        "seller_net_minor": items_total_minor - commission,
    }
    return FinancialSnapshot(**fields, sha256=_digest(fields), backfilled=backfilled)


def snapshot_of(order: Order) -> FinancialSnapshot | None:
    data = order.metadata.get("financial")
    return FinancialSnapshot.from_dict(data) if isinstance(data, dict) else None


def seller_net_minor(order: Order) -> int:
    """What the seller earns on this order.

    Orders created before the snapshot existed have none: they keep the legacy keys, and the
    order total as a last resort (the behaviour before the snapshot).
    """
    snapshot = snapshot_of(order)
    if snapshot is not None:
        return snapshot.seller_net_minor
    legacy = order.metadata.get("net_seller_minor", order.metadata.get("professional_payout_minor"))
    return legacy if legacy is not None else order.total_minor


def require_snapshot(order: Order) -> FinancialSnapshot:
    snapshot = snapshot_of(order)
    if snapshot is None:
        raise ConflictError(f"order {order.id} has no financial snapshot")
    return snapshot
