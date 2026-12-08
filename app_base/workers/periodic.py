"""Run one background job every few seconds until cancelled."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger("diddi_shop.periodic")


async def run_periodically(name: str, job: Callable[[], Awaitable[int]], interval_seconds: float) -> None:
    """A failing cycle is logged and the next one still runs. Jobs must be idempotent."""
    while True:
        try:
            done = await job()
            if done:
                logger.info("Background job done", extra={"job": name, "count": done})
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Background job cycle failed", extra={"job": name})
        await asyncio.sleep(interval_seconds)
