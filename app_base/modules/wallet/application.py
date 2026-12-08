import logging

from app_base.core.errors import ConflictError, NotFoundError
from app_base.modules.orders.domain.entities import Order
from app_base.modules.orders.domain.financial import snapshot_of
from app_base.modules.shops.domain import ShopRepository
from app_base.modules.wallet.domain import (
    SellerWallet,
    WalletEntry,
    WalletEntryType,
    WalletRepository,
)

logger = logging.getLogger("diddi_shop.wallet")


def earning_key(order_id: str) -> str:
    return f"diddishop:order:{order_id}:seller-earning:v1"


class SellerWalletService:
    def __init__(self, repository: WalletRepository, shops: ShopRepository, *, funds_hold_hours: int = 0) -> None:
        self.repository = repository
        self.shops = shops
        self.funds_hold_hours = funds_hold_hours

    async def credit_delivered_order(self, order: Order) -> WalletEntry | None:
        """Credit the seller's share once the order is delivered (idempotent on the order).

        With no hold delay the money is withdrawable at once; with one, it waits in `pending`.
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
        held = self.funds_hold_hours > 0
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
            },
        )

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
