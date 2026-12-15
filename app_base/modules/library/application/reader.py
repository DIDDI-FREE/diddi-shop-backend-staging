"""The protected reader: the buyer sees page images with their own watermark, never the file."""

import logging
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from time import monotonic

from app_base.core.errors import NotFoundError, RateLimitedError
from app_base.modules.catalog.domain.entities import ProductRepository
from app_base.modules.library.application.ports import DocumentStore, PageRenderer
from app_base.modules.library.domain.entities import Entitlement, EntitlementRepository, EntitlementStatus
from app_base.modules.orders.domain.interfaces import OrderRepository

logger = logging.getLogger("diddi_shop.reader")


class PageRateLimiter:
    """At most ``limit`` pages a minute for one reader: a person turns pages, a script copies a book."""

    def __init__(self, limit: int, clock: Callable[[], float] = monotonic) -> None:
        self.limit = limit
        self.clock = clock
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = self.clock()
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] > 60:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True


class ReaderService:
    def __init__(
        self,
        entitlements: EntitlementRepository,
        orders: OrderRepository,
        products: ProductRepository,
        store: DocumentStore,
        renderer: PageRenderer,
        limiter: PageRateLimiter,
    ) -> None:
        self.entitlements = entitlements
        self.orders = orders
        self.products = products
        self.store = store
        self.renderer = renderer
        self.limiter = limiter

    async def library(self, buyer_id: str) -> list[dict]:
        items = []
        for entitlement in await self.entitlements.list_for_buyer(buyer_id):
            if entitlement.status != EntitlementStatus.ACTIVE:
                continue
            product = await self.products.get(entitlement.product_id)
            items.append(self._describe(entitlement, product.title if product else ""))
        return items

    async def describe(self, entitlement_id: str, subject: str, *, privileged: bool = False) -> dict:
        entitlement = await self._readable(entitlement_id, subject, privileged)
        product = await self.products.get(entitlement.product_id)
        return self._describe(entitlement, product.title if product else "")

    async def page(self, entitlement_id: str, page_number: int, subject: str, *, privileged: bool = False) -> bytes:
        entitlement = await self._readable(entitlement_id, subject, privileged)
        if not 1 <= page_number <= entitlement.document_pages:
            raise NotFoundError("page not found")
        if not self.limiter.allow(subject):
            raise RateLimitedError("too many pages requested, wait a moment")
        path = await self.store.path_for(entitlement)
        image = await self.renderer.render(path, page_number - 1, await self._watermark(entitlement))
        if not privileged:
            await self.entitlements.record_read(entitlement.id)
        return image

    async def _readable(self, entitlement_id: str, subject: str, privileged: bool) -> Entitlement:
        entitlement = await self.entitlements.get(entitlement_id)
        # Someone else's entitlement looks like a missing one.
        if entitlement is None or (entitlement.buyer_id != subject and not privileged):
            raise NotFoundError("document not found")
        if entitlement.status != EntitlementStatus.ACTIVE and not privileged:
            raise NotFoundError("document not found")
        return entitlement

    async def _watermark(self, entitlement: Entitlement) -> list[str]:
        order = await self.orders.get(entitlement.order_id)
        label = (order.metadata.get("watermark") if order else None) or f"id {entitlement.buyer_id[:8]}"
        return [f"{label}", f"DiddiShop {entitlement.order_id[:8]} {datetime.now(UTC):%Y-%m-%d}"]

    @staticmethod
    def _describe(entitlement: Entitlement, title: str) -> dict:
        return {
            "id": entitlement.id,
            "product_id": entitlement.product_id,
            "title": title,
            "page_count": entitlement.document_pages,
            "granted_at": entitlement.granted_at,
        }
