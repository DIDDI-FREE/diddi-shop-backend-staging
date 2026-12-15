"""Run one background job every few seconds until cancelled."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from time import monotonic

from app_base.core.metrics import observe_job

logger = logging.getLogger("diddi_shop.periodic")


async def run_periodically(name: str, job: Callable[[], Awaitable[int]], interval_seconds: float) -> None:
    """A failing cycle is logged and the next one still runs. Jobs must be idempotent."""
    while True:
        started, outcome = monotonic(), "success"
        try:
            done = await job()
            if done:
                logger.info("Background job done", extra={"job": name, "count": done})
        except asyncio.CancelledError:
            raise
        except Exception:
            outcome = "error"
            logger.exception("Background job cycle failed", extra={"job": name})
        observe_job(name, outcome, monotonic() - started)
        await asyncio.sleep(interval_seconds)
