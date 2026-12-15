"""What visitors and buyers do in the app: one row per event, no name, phone, address or IP."""

from dataclasses import dataclass
from datetime import datetime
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


class UsageEventRepository(Protocol):
    async def add_many(self, events: list[UsageEvent]) -> int:
        """Store the events not seen before (by `event_id`). Returns how many were new."""
        ...
