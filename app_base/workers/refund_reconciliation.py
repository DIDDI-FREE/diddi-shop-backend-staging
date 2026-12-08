"""Background loop that finishes refunds left in REFUND_PENDING (ticket 253)."""

import asyncio
import logging

logger = logging.getLogger("diddi_shop.refund_reconciliation")


async def run_refund_reconciliation(finance_service, interval_seconds: float) -> None:
    """Read pending refunds back from DiddiPay every ``interval_seconds`` until cancelled.

    Several replicas may run it: settling an order is idempotent, a lost race is a no-op.
    """
    while True:
        try:
            settled = await finance_service.reconcile_pending_refunds()
            if settled:
                logger.info("Refunds settled", extra={"settled": settled})
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Refund reconciliation cycle failed")
        await asyncio.sleep(interval_seconds)
