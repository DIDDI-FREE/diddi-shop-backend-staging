import asyncio
import logging
from uuid import uuid4

from app_base.core.errors import ConflictError, DigitalDisabledError, ForbiddenError, NotFoundError
from app_base.modules.catalog.domain.entities import (
    ALLOWED_PRODUCT_IMAGE_MIME_TYPES,
    MAX_PENDING_PHOTO_UPLOADS,
    MAX_PRODUCT_PHOTOS,
    Product,
    ProductKind,
    ProductRepository,
    ProductStatus,
)
from app_base.modules.shops.domain.entities import ShopRepository, ShopStatus
from app_base.shared_kernel.money import ceil_xof


logger = logging.getLogger("diddi_shop.catalog")

MAX_CACHED_PHOTO_URLS = 10_000
PHOTO_LOOKUPS_AT_ONCE = 8


class CatalogService:
    def __init__(
        self, repository: ProductRepository, shops: ShopRepository, files=None, *, digital_enabled: bool = False
    ):
        self.repository = repository
        self.shops = shops
        self.files = files
        self.digital_enabled = digital_enabled
        self._photo_urls: dict[str, str] = {}  # a public photo address never changes: ask DiddiFiles once

    async def create(
        self, owner_id: str, shop_id: str, title: str, description: str, price_minor: int, stock: int | None,
        category: str, photo_file_ids: list[str], *, kind: ProductKind = ProductKind.PHYSICAL,
    ) -> Product:
        price_minor = ceil_xof(price_minor)
        shop = await self.shops.get(shop_id)
        if shop is None or shop.owner_id != owner_id:
            raise ForbiddenError("shop ownership invalid")
        if shop.status != ShopStatus.ACTIVE:
            raise ConflictError("suspended shop cannot publish products")
        if kind == ProductKind.DIGITAL:
            if not self.digital_enabled:
                raise DigitalDisabledError("digital products are not available")
            stock = 0  # no stock: and until the purchase flow exists, nothing can be added to a cart
        if stock is None:
            raise ValueError("a physical product needs a stock")
        if price_minor < 0 or stock < 0:
            raise ValueError("price and stock must be non-negative")
        if len(photo_file_ids) > MAX_PRODUCT_PHOTOS:
            raise ConflictError(f"a product cannot have more than {MAX_PRODUCT_PHOTOS} photos")
        if self.files is not None:
            for file_id in photo_file_ids:
                metadata = await self.files.metadata(file_id)
                if metadata.get("purpose") != "diddishop_product_image":
                    raise ConflictError("file purpose is not a DiddiShop product image")
                if metadata.get("mime_type") and metadata["mime_type"] not in ALLOWED_PRODUCT_IMAGE_MIME_TYPES:
                    raise ConflictError("unsupported product image format")
                if metadata.get("status") not in {None, "confirmed", "ready", "available"}:
                    raise ConflictError("product image is not confirmed")
        product = Product(
            str(uuid4()), shop_id, title, description, price_minor, "XOF", stock, category, photo_file_ids, kind=kind
        )
        await self.repository.save(product)
        return product

    async def publish(self, owner_id: str, product_id: str) -> Product:
        product = await self.get(product_id)
        shop = await self.shops.get(product.shop_id)
        if shop is None or shop.owner_id != owner_id:
            raise ForbiddenError("product ownership invalid")
        if product.status not in {ProductStatus.DRAFT, ProductStatus.PAUSED}:
            raise ConflictError("only draft or paused products can be published")
        if product.kind == ProductKind.DIGITAL and not self.digital_enabled:
            raise DigitalDisabledError("digital products are not available")
        if product.kind == ProductKind.DIGITAL and not product.document_file_id:
            raise ConflictError("a digital product needs its document before publication")
        product.status = ProductStatus.PUBLISHED
        await self.repository.save(product)
        return product

    async def pause(self, owner_id: str, product_id: str) -> Product:
        product = await self.get(product_id)
        shop = await self.shops.get(product.shop_id)
        if shop is None or shop.owner_id != owner_id:
            raise ForbiddenError("product ownership invalid")
        if product.status != ProductStatus.PUBLISHED:
            raise ConflictError("only published products can be paused")
        product.status = ProductStatus.PAUSED
        await self.repository.save(product)
        return product

    async def retire(self, owner_id: str, product_id: str) -> Product:
        product = await self.get(product_id)
        shop = await self.shops.get(product.shop_id)
        if shop is None or shop.owner_id != owner_id:
            raise ForbiddenError("product ownership invalid")
        if product.status == ProductStatus.RETIRED:
            return product
        product.status = ProductStatus.RETIRED
        await self.repository.save(product)
        return product

    async def get(self, product_id: str) -> Product:
        product = await self.repository.get(product_id)
        if product is None:
            raise NotFoundError("product not found")
        return product

    async def get_visible(self, product_id: str, viewer_id: str | None, privileged: bool = False) -> Product:
        """Read a product; a draft is only visible to its shop owner and operators."""
        product = await self.get(product_id)
        if product.status == ProductStatus.DRAFT and not privileged:
            shop = await self.shops.get(product.shop_id)
            if viewer_id is None or shop is None or shop.owner_id != viewer_id:
                raise NotFoundError("product not found")
        return product

    async def list_published(
        self,
        *,
        shop_id: str | None = None,
        category: str | None = None,
        search: str | None = None,
        kind: str | None = None,
    ) -> list[Product]:
        products = await self.repository.list_published(shop_id, category, search)
        if kind is None:
            return products
        return [product for product in products if product.kind.value == kind]

    async def list_for_shop(self, shop_id: str, owner_id: str | None = None) -> list[Product]:
        if owner_id is not None:
            shop = await self.shops.get(shop_id)
            if shop is None or shop.owner_id != owner_id:
                raise ForbiddenError("shop ownership invalid")
        return await self.repository.list_for_shop(shop_id)

    async def list_for_owner(self, owner_id: str, shop_id: str | None = None) -> list[Product]:
        shops = [await self.shops.get(shop_id)] if shop_id else await self.shops.list_for_owner(owner_id)
        if shop_id and (shops[0] is None or shops[0].owner_id != owner_id):
            raise ForbiddenError("shop ownership invalid")
        products: list[Product] = []
        for shop in shops:
            if shop is not None:
                products.extend(await self.repository.list_for_shop(shop.id))
        return products

    async def update(
        self,
        owner_id: str,
        product_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        price_minor: int | None = None,
        stock: int | None = None,
        category: str | None = None,
    ) -> Product:
        if price_minor is not None:
            price_minor = ceil_xof(price_minor)
        product = await self.get(product_id)
        shop = await self.shops.get(product.shop_id)
        if shop is None or shop.owner_id != owner_id:
            raise ForbiddenError("product ownership invalid")
        if stock is not None and product.kind == ProductKind.DIGITAL:
            raise ConflictError("a digital product has no stock")
        if price_minor is not None and price_minor < 0:
            raise ValueError("price must be non-negative")
        if stock is not None and stock < 0:
            raise ValueError("stock must be non-negative")
        for field, value in {
            "title": title,
            "description": description,
            "price_minor": price_minor,
            "stock": stock,
            "category": category,
        }.items():
            if value is not None:
                setattr(product, field, value)
        await self.repository.save(product)
        return product

    async def add_photo(self, owner_id: str, product_id: str, file_id: str) -> Product:
        product = await self.get(product_id)
        shop = await self.shops.get(product.shop_id)
        if shop is None or shop.owner_id != owner_id:
            raise ForbiddenError("product ownership invalid")
        if self.files is None:
            raise ConflictError("DiddiFiles is not configured")
        # DiddiFiles knows only DiddiShop's technical identity, not the seller:
        # only a file whose upload session was issued for this very product may
        # be attached, never another seller's file.
        if file_id not in product.photo_file_ids and file_id not in product.pending_photo_file_ids:
            raise ConflictError("file was not uploaded for this product")
        if len(product.photo_file_ids) >= MAX_PRODUCT_PHOTOS and file_id not in product.photo_file_ids:
            raise ConflictError(f"a product cannot have more than {MAX_PRODUCT_PHOTOS} photos")
        await self.files.confirm_upload(file_id)
        metadata = await self.files.metadata(file_id)
        if metadata.get("purpose") != "diddishop_product_image":
            raise ConflictError("file purpose is not a DiddiShop product image")
        if metadata.get("mime_type") and metadata["mime_type"] not in ALLOWED_PRODUCT_IMAGE_MIME_TYPES:
            raise ConflictError("unsupported product image format")
        if metadata.get("status") not in {None, "confirmed", "ready", "available"}:
            raise ConflictError("product image is not confirmed")
        if file_id not in product.photo_file_ids:
            product.photo_file_ids.append(file_id)
        if file_id in product.pending_photo_file_ids:
            product.pending_photo_file_ids.remove(file_id)
        await self.repository.save(product)
        return product

    async def create_photo_upload_session(
        self,
        owner_id: str,
        product_id: str,
        filename: str,
        content_type: str,
        size_bytes: int,
    ) -> dict:
        product = await self.get(product_id)
        shop = await self.shops.get(product.shop_id)
        if shop is None or shop.owner_id != owner_id:
            raise ForbiddenError("product ownership invalid")
        if self.files is None:
            raise ConflictError("DiddiFiles is not configured")
        session = await self.files.create_upload_session({
            "filename": filename,
            "mime_type": content_type,
            "size_bytes": size_bytes,
            "module_owner": "diddishop",
            "purpose": "diddishop_product_image",
            "metadata": {"product_id": product_id},
        })
        file_id = str(session.get("file_id") or "")
        if file_id and file_id not in product.pending_photo_file_ids:
            product.pending_photo_file_ids.append(file_id)
            del product.pending_photo_file_ids[:-MAX_PENDING_PHOTO_UPLOADS]
            await self.repository.save(product)
        return session

    async def photo_entries(self, products: list[Product]) -> dict[str, list[tuple[str, str]]]:
        """(file id, address) of every photo of these products. Each address is asked once, a few at a time; a
        photo whose address cannot be read is left out instead of failing the whole page."""
        if self.files is None:
            return {product.id: [] for product in products}
        missing = {fid for p in products for fid in p.photo_file_ids if fid not in self._photo_urls}
        gate = asyncio.Semaphore(PHOTO_LOOKUPS_AT_ONCE)

        async def lookup(file_id: str) -> None:
            async with gate:
                try:
                    url = await self.files.public_or_signed_url(file_id)
                except Exception:
                    logger.warning("catalog.photo_unavailable", extra={"file_id": file_id})
                    return
            if len(self._photo_urls) >= MAX_CACHED_PHOTO_URLS:
                self._photo_urls.clear()
            self._photo_urls[file_id] = url

        await asyncio.gather(*(lookup(file_id) for file_id in missing))
        return {
            product.id: [(fid, self._photo_urls[fid]) for fid in product.photo_file_ids if fid in self._photo_urls]
            for product in products
        }

    async def photo_urls(self, product: Product) -> list[str]:
        return [url for _file_id, url in (await self.photo_entries([product]))[product.id]]

    async def decrement(self, product_id: str, quantity: int, operation_id: str) -> Product:
        return await self.repository.apply_stock(product_id, -quantity, operation_id)

    async def restore(self, product_id: str, quantity: int, operation_id: str) -> Product:
        return await self.repository.apply_stock(product_id, quantity, operation_id)
