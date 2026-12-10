"""Ticket 249: a seller can only attach a file whose upload session was issued for their product."""
import pytest

from app_base.core.errors import ConflictError
from app_base.modules.catalog.application.use_cases import CatalogService
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository


class Files:
    def __init__(self):
        self.count = 0

    async def create_upload_session(self, payload):
        self.count += 1
        return {"file_id": f"file-{self.count}", "upload": payload}

    async def confirm_upload(self, file_id):
        return {"file_id": file_id, "status": "confirmed"}

    async def metadata(self, file_id):
        return {"purpose": "diddishop_product_image", "status": "confirmed"}


async def _two_sellers():
    shops, products = InMemoryShopRepository(), InMemoryProductRepository()
    service = ShopService(shops)
    shop_a = await service.create("seller-A", "A", "Pickup", 3.8, 11.5)
    shop_b = await service.create("seller-B", "B", "Pickup", 3.8, 11.5)
    catalog = CatalogService(products, shops, Files())
    product_a = await catalog.create("seller-A", shop_a.id, "a", "", 100, 1, "books", [])
    product_b = await catalog.create("seller-B", shop_b.id, "b", "", 100, 1, "books", [])
    return catalog, product_a, product_b


@pytest.mark.asyncio
async def test_seller_cannot_attach_another_sellers_file():
    catalog, product_a, product_b = await _two_sellers()
    b_session = await catalog.create_photo_upload_session("seller-B", product_b.id, "b.png", "image/png", 10)
    with pytest.raises(ConflictError):
        await catalog.add_photo("seller-A", product_a.id, b_session["file_id"])
    assert (await catalog.get(product_a.id)).photo_file_ids == []


@pytest.mark.asyncio
async def test_unknown_file_id_is_refused():
    catalog, product_a, _ = await _two_sellers()
    with pytest.raises(ConflictError):
        await catalog.add_photo("seller-A", product_a.id, "never-issued")


@pytest.mark.asyncio
async def test_own_file_is_attached_once_and_attach_is_idempotent():
    catalog, product_a, _ = await _two_sellers()
    session = await catalog.create_photo_upload_session("seller-A", product_a.id, "a.png", "image/png", 10)
    for _ in range(2):
        product = await catalog.add_photo("seller-A", product_a.id, session["file_id"])
    assert product.photo_file_ids == [session["file_id"]]
    assert product.pending_photo_file_ids == []


@pytest.mark.asyncio
async def test_pending_uploads_are_bounded():
    catalog, product_a, _ = await _two_sellers()
    for _ in range(25):
        await catalog.create_photo_upload_session("seller-A", product_a.id, "a.png", "image/png", 10)
    assert len((await catalog.get(product_a.id)).pending_photo_file_ids) == 16
