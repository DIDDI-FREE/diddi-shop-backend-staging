"""One-off credit of the orders delivered before the seller wallet existed (lot W7).

Run by an operator, never at startup: `python -m app_base.workers.backfill_seller_wallets`. It reads
the delivered orders, gives each the financial snapshot it never had (computed once, with the
commission in force when the backfill runs, flagged `backfilled`) and credits the seller share
through the same idempotent line as a live delivery. Running it twice credits nothing twice.
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.domain.financial import build_financial_snapshot, snapshot_of
from app_base.modules.wallet.application.use_cases import (
    SellerWalletService,
    delivered_at_of,
    earning_key,
)

logger = logging.getLogger("diddi_shop.wallet_backfill")

SCANNED_STATUSES = [FulfillmentStatus.DELIVERED, FulfillmentStatus.DISPUTED, FulfillmentStatus.CLOSED]
# The seller keeps nothing of a refunded order; a partly refunded one needs a human to say how much.
NOT_CREDITED = {PaymentStatus.REFUNDED, PaymentStatus.REFUND_PENDING}


@dataclass
class BackfillReport:
    dry_run: bool
    commission_bps: int
    scanned: int = 0
    credited: int = 0
    already_credited: int = 0
    total_credited_minor: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    needs_review: list[str] = field(default_factory=list)

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1


def was_delivered(order: Order) -> bool:
    """A CLOSED order may have been returned or failed instead: only a real delivery counts."""
    if delivered_at_of(order) is not None:
        return True
    return any(str(step.get("to")) == FulfillmentStatus.DELIVERED.value for step in order.status_history)


class WalletBackfillService:
    def __init__(self, orders, wallet: SellerWalletService, *, commission_bps: int, page_size: int = 200) -> None:
        self.orders = orders
        self.wallet = wallet
        self.commission_bps = commission_bps
        self.page_size = page_size

    async def run(self, *, dry_run: bool = True, now: datetime | None = None) -> BackfillReport:
        report = BackfillReport(dry_run=dry_run, commission_bps=self.commission_bps)
        now = now or datetime.now(UTC)
        after_id = None
        while True:
            page = await self.orders.list_page(statuses=SCANNED_STATUSES, after_id=after_id, limit=self.page_size)
            if not page:
                return report
            for order in page:
                report.scanned += 1
                await self._one(order, report, now)
            after_id = page[-1].id

    async def _one(self, order: Order, report: BackfillReport, now: datetime) -> None:
        if not was_delivered(order):
            return report.skip("never_delivered")
        if order.payment_status in NOT_CREDITED:
            return report.skip("refunded")
        if order.payment_status == PaymentStatus.PARTIALLY_REFUNDED:
            report.needs_review.append(order.id)
            return report.skip("partially_refunded_needs_review")
        if order.payment_status == PaymentStatus.PENDING:
            return report.skip("never_paid")
        snapshot = snapshot_of(order)
        if snapshot is None:
            items = order.metadata.get("items_total")
            if items is None:
                return report.skip("no_amounts_to_rebuild_snapshot")
            snapshot = build_financial_snapshot(
                items_total_minor=int(items),
                delivery_fee_minor=int(order.metadata.get("delivery_fee") or 0),
                discount_minor=int(order.metadata.get("rewards_discount_minor") or 0),
                commission_bps=self.commission_bps,
                currency=order.currency,
                backfilled=True,
            )
        if snapshot.seller_net_minor <= 0:
            return report.skip("nothing_earned")
        if await self.wallet.shops.get(order.shop_id) is None:
            return report.skip("unknown_shop")
        lines = await self.wallet.repository.list_entries(order.shop_id, limit=100, order_id=order.id)
        if any(line.idempotency_key == earning_key(order.id) for line in lines):
            report.already_credited += 1
            return
        report.credited += 1
        report.total_credited_minor += snapshot.seller_net_minor
        if report.dry_run:
            return
        order.metadata["financial"] = snapshot.to_dict()
        await self.orders.save(order)
        await self.wallet.credit_delivered_order(order, now=now)
        logger.info("wallet.backfilled", extra={"order_id": order.id, "net": snapshot.seller_net_minor})
