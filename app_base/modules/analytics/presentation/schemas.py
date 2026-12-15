from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

_ID = r"^[A-Za-z0-9_-]{8,64}$"
_VERSION = r"^[0-9A-Za-z.+_-]{1,32}$"
_LABEL = r"^[A-Za-z0-9 ,._()/+-]{1,64}$"


class EventContext(BaseModel):
    """What the device is. Descriptive only: nothing here identifies a person."""

    platform: Literal["ios", "android", "web"]
    app_version: str | None = Field(default=None, pattern=_VERSION)
    os_version: str | None = Field(default=None, pattern=_VERSION)
    device_model: str | None = Field(default=None, pattern=_LABEL)  # the app only: "iPhone15,3", "SM-A546B"
    browser: str | None = Field(default=None, pattern=_LABEL)  # the web only
    locale: str | None = Field(default=None, pattern=r"^[A-Za-z]{2,3}([_-][A-Za-z0-9]{2,8})?$", max_length=16)


class UsageEventIn(BaseModel):
    event_id: str = Field(pattern=_ID)  # chosen by the app: sending the same event again counts once
    # Not restricted to a list: a type this version does not know is ignored, so the app can move ahead of the server.
    type: str = Field(min_length=1, max_length=32)
    occurred_at: datetime
    product_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    shop_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    quantity: int | None = Field(default=None, ge=1, le=1000)
    screen: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,40}$")


class UsageEventBatch(BaseModel):
    anonymous_id: str = Field(pattern=_ID)  # random, created by the app at first launch, renewed at logout
    session_id: str | None = Field(default=None, pattern=_ID)
    context: EventContext
    events: list[UsageEventIn] = Field(min_length=1, max_length=50)


class UsageEventReceipt(BaseModel):
    accepted: int
    ignored: int  # unknown type, too old or in the future, or already received
