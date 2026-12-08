from app_base.modules.orders.domain.entities import FulfillmentStatus, Order


class InMemoryOrderRepository:
    def __init__(self):
        self._orders: dict[str, Order] = {}

    async def get(self, order_id: str) -> Order | None:
        return self._orders.get(order_id)

    async def create(self, order: Order) -> None:
        if order.id in self._orders:
            raise ValueError(f"order {order.id} already exists")
        self._orders[order.id] = order

    async def save(self, order: Order) -> None:
        self._orders[order.id] = order

    async def list_for_shop(self, shop_id: str) -> list[Order]:
        return [order for order in self._orders.values() if order.shop_id == shop_id]

    async def list_page(
        self, *, statuses: list[FulfillmentStatus], after_id: str | None = None, limit: int = 200
    ) -> list[Order]:
        wanted = set(statuses)
        rows = sorted((o for o in self._orders.values() if o.fulfillment_status in wanted), key=lambda o: o.id)
        return [o for o in rows if after_id is None or o.id > after_id][:limit]
