"""What visitors and buyers do in the app: one row per event, no name, phone, address or IP."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

# Reported by the app. Purchases and refunds are never taken from the app: the server knows them.
EVENT_TYPES = frozenset({
    "product_impression",  # shown in a list
    "product_click",  # opened from a list
    "product_view",  # the product page was displayed
    "cart_add",
    "cart_remove",
    "cart_quantity",
    "checkout_start",
})
PLATFORMS = frozenset({"ios", "android", "web"})
ORDER_PLACED = "order_placed"  # written by the server when a checkout creates an order, never accepted from the app


@dataclass(frozen=True)
class UsageEvent:
    event_id: str
    type: str
    occurred_at: datetime
    received_at: datetime
    anonymous_id: str
    user_id: str | None  # from the access token, never from the request body
    session_id: str | None
    platform: str
    product_id: str | None = None
    shop_id: str | None = None
    quantity: int | None = None
    screen: str | None = None
    app_version: str | None = None
    os_version: str | None = None
    device_model: str | None = None
    browser: str | None = None
    locale: str | None = None
    source: str = "client"


@dataclass(frozen=True)
class ProductDayTotals:
    """What happened to one product during one day (UTC). Kept after the raw events are purged."""

    day: date
    product_id: str
    shop_id: str | None
    impressions: int = 0
    clicks: int = 0
    views: int = 0
    cart_adds: int = 0
    checkout_starts: int = 0
    orders_placed: int = 0  # an order was created, paid or not
    units_ordered: int = 0
    abandoned_carts: int = 0  # buyers who added it and did not order it within the waiting time


class UsageEventRepository(Protocol):
    async def add_many(self, events: list[UsageEvent]) -> int:
        """Store the events not seen before (by `event_id`). Returns how many were new."""
        ...

    async def day_totals(
        self, start: datetime, end: datetime, now: datetime, abandon_after: timedelta
    ) -> list[ProductDayTotals]:
        """Count the events that happened in [start, end), per product. `day` is the day of `start`. A buyer who added
        a product and did not order it within `abandon_after` is an abandoned cart, once that time has passed."""
        ...

    async def link_anonymous(self, anonymous_id: str, user_id: str) -> int:
        """The device now belongs to this account: give it the events it sent before the login."""
        ...

    async def replace_day_totals(self, day: date, totals: list[ProductDayTotals]) -> None:
        """Make the stored totals of that day exactly `totals`: counting again gives the same result."""
        ...

    async def purge_received_before(self, cutoff: datetime) -> int:
        """Delete the raw events received before `cutoff`. Returns how many."""
        ...


def abandoned_buyers(
    adds: list[tuple[str, str, datetime]], orders: list[tuple[str, str, datetime]], now: datetime,
    abandon_after: timedelta,
) -> dict[str, int]:
    """How many buyers added each product and did not order it in time. `adds` and `orders` are
    (product, buyer, when); a buyer is the account when there is one, else the device. A buyer who added the same
    product twice counts once. An add is judged only when its waiting time is over."""
    def aware(moment: datetime) -> datetime:
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)

    bought = {}
    for product, buyer, when in orders:
        bought.setdefault((product, buyer), []).append(aware(when))
    abandoned: set[tuple[str, str]] = set()
    for product, buyer, when in adds:
        when = aware(when)
        if when + abandon_after > now:
            continue
        if not any(when <= order <= when + abandon_after for order in bought.get((product, buyer), [])):
            abandoned.add((product, buyer))
    counts: dict[str, int] = {}
    for product, _buyer in abandoned:
        counts[product] = counts.get(product, 0) + 1
    return counts
