import logging
from datetime import UTC, datetime, timedelta

from app_base.core.errors import ConflictError, NotFoundError
from app_base.modules.orders.domain.entities import Order
from app_base.modules.orders.domain.financial import snapshot_of
from app_base.modules.shops.domain.entities import ShopRepository
from app_base.modules.wallet.domain.entities import (
    SellerWallet,
    WalletEntry,
    WalletEntryType,
    WalletRepository,
)

logger = logging.getLogger("diddi_shop.wallet")


def delivered_at_of(order: Order) -> datetime | None:
    """When the order was delivered: a datetime in memory, an ISO string once stored."""
    value = order.metadata.get("delivered_at")
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return None


def release_key(order_id: str) -> str:
    return f"diddishop:order:{order_id}:seller-release:v1"


def earning_key(order_id: str) -> str:
    return f"diddishop:order:{order_id}:seller-earning:v1"


def reversal_key(order_id: str, operation: str) -> str:
    return f"diddishop:order:{order_id}:seller-reversal:{operation}"


class SellerWalletService:
    def __init__(
        self, repository: WalletRepository, shops: ShopRepository, *, funds_hold_hours: int = 0, claims=None
    ) -> None:
        self.repository = repository
        self.shops = shops
        self.funds_hold_hours = funds_hold_hours
        self.claims = claims  # to keep money held while a claim is open on its order

    async def credit_delivered_order(self, order: Order, *, now: datetime | None = None) -> WalletEntry | None:
        """Credit the seller's share once the order is delivered (idempotent on the order).

        With no hold delay the money is withdrawable at once; with one, it waits in `pending` until
        `delivered_at` + the delay (an old delivery, credited late, is already past it).
        An order without a financial snapshot is never credited with a guessed amount: it is
        logged, and the one-off backfill (lot W7) will credit it.
        """
        snapshot = snapshot_of(order)
        if snapshot is None:
            logger.warning("wallet.credit_skipped_no_snapshot", extra={"order_id": order.id})
            return None
        if snapshot.seller_net_minor <= 0:
            return None
        shop = await self.shops.get(order.shop_id)
        if shop is None:
            logger.error("wallet.credit_skipped_unknown_shop", extra={"order_id": order.id, "shop_id": order.shop_id})
            return None
        delivered_at = delivered_at_of(order) or (now or datetime.now(UTC))
        held = self.funds_hold_hours > 0 and delivered_at + timedelta(hours=self.funds_hold_hours) > (now or datetime.now(UTC))
        net = snapshot.seller_net_minor
        return await self.repository.apply_entry(
            order.shop_id,
            shop.owner_id,
            WalletEntryType.ORDER_PENDING if held else WalletEntryType.ORDER_AVAILABLE,
            net,
            idempotency_key=earning_key(order.id),
            pending_delta=net if held else 0,
            available_delta=0 if held else net,
            order_id=order.id,
            metadata={
                "items_total_minor": snapshot.items_total_minor,
                "commission_bps": snapshot.commission_bps,
                "commission_minor": snapshot.commission_minor,
                "snapshot_sha256": snapshot.sha256,
                "backfilled": snapshot.backfilled,
                "hold_hours": self.funds_hold_hours,
                **({"release_at": (delivered_at + timedelta(hours=self.funds_hold_hours)).isoformat()} if held else {}),
            },
        )

    async def release_due_funds(self, now: datetime | None = None, limit: int = 100) -> int:
        """Move earnings from `pending` to `available` once their hold delay has ended.

        Money stays held while a claim is open on its order. Idempotent: one `order_released` line per
        order, for whatever is still pending (a refund may already have taken part of it back).
        Returns the number of orders released.
        """
        now = now or datetime.now(UTC)
        released = 0
        for held in await self.repository.list_pending_orders(limit=limit):
            try:
                lines = await self.repository.list_entries(held.shop_id, limit=100, order_id=held.order_id)
                earning = next((line for line in lines if line.idempotency_key == earning_key(held.order_id)), None)
                if earning is None or now < self._release_at(earning):
                    continue
                if self.claims is not None and await self.claims.get_open_for_order(held.order_id):
                    continue
                shop = await self.shops.get(held.shop_id)
                entry = await self.repository.apply_entry(
                    held.shop_id,
                    shop.owner_id if shop else "",
                    WalletEntryType.ORDER_RELEASED,
                    held.pending_minor,
                    idempotency_key=release_key(held.order_id),
                    pending_delta=-held.pending_minor,
                    available_delta=held.pending_minor,
                    order_id=held.order_id,
                    metadata={"released_at": now.isoformat()},
                )
                released += 1 if entry is not None else 0
            except Exception:
                logger.exception("wallet.release_failed", extra={"order_id": held.order_id})
        return released

    def _release_at(self, earning: WalletEntry) -> datetime:
        stored = earning.metadata.get("release_at")
        if isinstance(stored, str):
            try:
                value = datetime.fromisoformat(stored)
                return value if value.tzinfo else value.replace(tzinfo=UTC)
            except ValueError:
                pass
        created = earning.created_at if earning.created_at.tzinfo else earning.created_at.replace(tzinfo=UTC)
        return created + timedelta(hours=self.funds_hold_hours)

    async def reverse_for_refund(self, order: Order, refunded_minor: int, operation: str) -> WalletEntry | None:
        """Take back, pro rata, the seller share of an order the buyer is refunded for.

        Only an order the wallet actually credited is reversed (a refund before delivery touches
        nothing). The line is written when the refund is asked, not when it is settled, so the
        seller cannot withdraw money that is already owed back. Money held in `pending` for this
        order is taken first; the rest comes from `available`, which may go below zero (a debt).
        Never more than the order earned, over all its refunds. Idempotent on `operation`.
        """
        snapshot = snapshot_of(order)
        if snapshot is None or order.total_minor <= 0 or refunded_minor <= 0:
            return None
        lines = await self.repository.list_entries(order.shop_id, limit=100, order_id=order.id)
        if not any(line.idempotency_key == earning_key(order.id) for line in lines):
            return None  # never credited: nothing to take back
        already = sum(line.amount_minor for line in lines if line.entry_type == WalletEntryType.ORDER_REVERSED)
        share = -(-snapshot.seller_net_minor * min(refunded_minor, order.total_minor) // order.total_minor)
        amount = min(share, snapshot.seller_net_minor - already)
        if amount <= 0:
            return None
        held = max(0, sum(line.pending_delta for line in lines))
        from_pending = min(amount, held)
        shop = await self.shops.get(order.shop_id)
        return await self.repository.apply_entry(
            order.shop_id,
            shop.owner_id if shop else "",
            WalletEntryType.ORDER_REVERSED,
            amount,
            idempotency_key=reversal_key(order.id, operation),
            pending_delta=-from_pending,
            available_delta=-(amount - from_pending),
            order_id=order.id,
            metadata={
                "refunded_minor": refunded_minor,
                "order_total_minor": order.total_minor,
                "seller_net_minor": snapshot.seller_net_minor,
                "operation": operation,
            },
        )

    async def list_wallets(self, *, negative_only: bool = False, limit: int = 50, offset: int = 0):
        return await self.repository.list_wallets(negative_only=negative_only, limit=limit, offset=offset)

    async def total_debt(self) -> int:
        return await self.repository.total_debt()

    async def ensure_owner(self, shop_id: str, actor_id: str):
        return await self._own_shop(shop_id, actor_id)

    async def _own_shop(self, shop_id: str, actor_id: str):
        shop = await self.shops.get(shop_id)
        if shop is None:
            raise NotFoundError("shop not found")
        if shop.owner_id != actor_id:
            raise ConflictError("shop ownership invalid")
        return shop

    async def get_wallet(self, shop_id: str, actor_id: str) -> SellerWallet:
        shop = await self._own_shop(shop_id, actor_id)
        return await self.repository.get_by_shop(shop_id) or SellerWallet(shop_id, shop.owner_id)

    async def list_entries(
        self, shop_id: str, actor_id: str, *, limit: int = 50, offset: int = 0, order_id: str | None = None
    ) -> list[WalletEntry]:
        await self._own_shop(shop_id, actor_id)
        return await self.repository.list_entries(shop_id, limit=limit, offset=offset, order_id=order_id)
