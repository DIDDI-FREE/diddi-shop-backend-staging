import logging
from uuid import uuid4

from app_base.core.errors import ConflictError, ForbiddenError, NotFoundError
from app_base.modules.shops.domain.entities import Shop, ShopRepository, ShopStatus


logger = logging.getLogger("diddi_shop.shops")

SHOP_LOGO_PURPOSE = "diddishop_shop_logo"  # a public-read purpose at DiddiFiles
SHOP_LOGO_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
MAX_PENDING_LOGO_UPLOADS = 8


class ShopService:
    def __init__(self, repository: ShopRepository, files=None):
        self.repository = repository
        self.files = files
        self._logo_urls: dict[str, str] = {}  # a public address never changes: ask DiddiFiles once

    async def create(
        self, owner_id: str, name: str, pickup_address: str, latitude: float, longitude: float,
        *, description: str = "", city: str = "",
    ) -> Shop:
        shop = Shop(str(uuid4()), owner_id, name, pickup_address, latitude, longitude, description=description, city=city)
        await self.repository.save(shop)
        return shop

    async def list_all(self, query: str | None, status: str | None, limit: int, offset: int) -> list[Shop]:
        return await self.repository.list_all(query, status, limit, offset)

    async def get_owned(self, shop_id: str, owner_id: str) -> Shop:
        shop = await self.repository.get(shop_id)
        if shop is None:
            raise NotFoundError("shop not found")
        if shop.owner_id != owner_id:
            raise ForbiddenError("shop does not belong to actor")
        return shop

    async def get(self, shop_id: str) -> Shop:
        shop = await self.repository.get(shop_id)
        if shop is None:
            raise NotFoundError("shop not found")
        return shop

    async def get_public(self, shop_id: str) -> Shop:
        return await self.get(shop_id)

    async def list_for_owner(self, owner_id: str) -> list[Shop]:
        return await self.repository.list_for_owner(owner_id)

    async def set_status(self, shop_id: str, owner_id: str, status: ShopStatus) -> Shop:
        shop = await self.get_owned(shop_id, owner_id)
        shop.status = status
        await self.repository.save(shop)
        return shop

    async def logo_url(self, shop: Shop) -> str | None:
        """The shop's public logo address; a missing or unreachable logo never breaks the shop page."""
        if not shop.logo_file_id or self.files is None:
            return None
        if shop.logo_file_id not in self._logo_urls:
            try:
                self._logo_urls[shop.logo_file_id] = await self.files.public_or_signed_url(shop.logo_file_id)
            except Exception:
                logger.warning("shop.logo_unavailable", extra={"shop_id": shop.id})
                return None
        return self._logo_urls[shop.logo_file_id]

    async def create_logo_upload_session(
        self, owner_id: str, shop_id: str, filename: str, content_type: str, size_bytes: int
    ) -> dict:
        shop = await self.get_owned(shop_id, owner_id)
        if self.files is None:
            raise ConflictError("DiddiFiles is not configured")
        session = await self.files.create_upload_session({
            "filename": filename,
            "mime_type": content_type,
            "size_bytes": size_bytes,
            "module_owner": "diddishop",
            "purpose": SHOP_LOGO_PURPOSE,
            "metadata": {"shop_id": shop_id},
        })
        file_id = str(session.get("file_id") or "")
        if file_id and file_id not in shop.pending_logo_file_ids:
            shop.pending_logo_file_ids.append(file_id)
            del shop.pending_logo_file_ids[:-MAX_PENDING_LOGO_UPLOADS]
            await self.repository.save(shop)
        return session

    async def attach_logo(self, owner_id: str, shop_id: str, file_id: str) -> Shop:
        shop = await self.get_owned(shop_id, owner_id)
        if self.files is None:
            raise ConflictError("DiddiFiles is not configured")
        # DiddiFiles does not know the seller: only a file issued for this very shop may be attached.
        if file_id not in shop.pending_logo_file_ids:
            raise ConflictError("file was not uploaded for this shop")
        await self.files.confirm_upload(file_id)
        metadata = await self.files.metadata(file_id)
        if metadata.get("purpose") != SHOP_LOGO_PURPOSE:
            raise ConflictError("file purpose is not a shop logo")
        if metadata.get("mime_type") not in SHOP_LOGO_MIME_TYPES:
            raise ConflictError("unsupported logo format")
        if metadata.get("status") not in {None, "confirmed", "ready", "available"}:
            raise ConflictError("logo is not confirmed")
        shop.logo_file_id = file_id
        shop.pending_logo_file_ids.remove(file_id)
        await self.repository.save(shop)
        return shop

    async def update(self, shop_id: str, owner_id: str, **changes: object) -> Shop:
        shop = await self.get_owned(shop_id, owner_id)
        for field_name, value in changes.items():
            if value is not None:
                setattr(shop, field_name, value)
        await self.repository.save(shop)
        return shop
