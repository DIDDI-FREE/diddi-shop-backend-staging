"""V1: the public shop page shows what a visitor needs, and keeps the seller's private data private."""

import httpx
import pytest

from app_base.core.api_contracts import shop_response
from app_base.core.auth_deps import Actor
from app_base.core.errors import ConflictError, ForbiddenError
from app_base.modules.shops.application.use_cases import SHOP_LOGO_PURPOSE, ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository
from app_base.modules.shops.presentation.router import get_shop

PRIVATE = {"owner_id", "pickup_address", "pickup_latitude", "pickup_longitude"}


class Files:
    def __init__(self, purpose=SHOP_LOGO_PURPOSE, mime="image/png", public_fails=False):
        self.purpose, self.mime, self.public_fails = purpose, mime, public_fails
        self.sessions, self.urls = [], 0

    async def create_upload_session(self, payload):
        self.sessions.append(payload)
        return {"file_id": f"logo-{len(self.sessions)}", "status": "pending", "upload": {}}

    async def confirm_upload(self, file_id):
        return {}

    async def metadata(self, file_id):
        return {"purpose": self.purpose, "mime_type": self.mime, "status": "available"}

    async def public_or_signed_url(self, file_id):
        self.urls += 1
        if self.public_fails:
            raise httpx.HTTPStatusError("409", request=httpx.Request("GET", "http://x"), response=httpx.Response(409))
        return f"https://files.test/{file_id}.png"


async def _service(files=None):
    service = ShopService(InMemoryShopRepository(), files if files is not None else Files())
    shop = await service.create("seller-1", "Chez Awa", "12 rue X", 4.05, 9.7, description="Tissus", city="Douala")
    return service, shop


@pytest.mark.asyncio
async def test_a_visitor_sees_name_description_city_and_logo_but_nothing_private():
    service, shop = await _service()
    session = await service.create_logo_upload_session("seller-1", shop.id, "logo.png", "image/png", 1000)
    await service.attach_logo("seller-1", shop.id, session["file_id"])

    for viewer in (None, Actor("someone", "user")):
        body = await get_shop(shop.id, viewer, service)
        assert (body["name"], body["description"], body["city"]) == ("Chez Awa", "Tissus", "Douala")
        assert body["logo_url"] == "https://files.test/logo-1.png"
        assert PRIVATE.isdisjoint(k for k, v in body.items() if v is not None)


@pytest.mark.asyncio
async def test_the_owner_and_operators_still_see_the_private_fields():
    service, shop = await _service()
    for viewer in (Actor("seller-1", "user"), Actor("agent", "support"), Actor("root", "admin")):
        body = await get_shop(shop.id, viewer, service)
        assert body["owner_id"] == "seller-1" and body["pickup_address"] == "12 rue X"
        assert (body["pickup_latitude"], body["pickup_longitude"]) == (4.05, 9.7)


@pytest.mark.asyncio
async def test_description_and_city_can_be_changed_and_cleared_by_the_owner_only():
    service, shop = await _service()
    updated = await service.update(shop.id, "seller-1", description="", city="Yaoundé")
    assert (updated.description, updated.city) == ("", "Yaoundé")
    with pytest.raises(ForbiddenError):
        await service.update(shop.id, "intruder", city="Paris")


@pytest.mark.asyncio
async def test_a_logo_is_attached_only_if_it_was_uploaded_for_this_shop_and_is_an_image():
    service, shop = await _service()
    with pytest.raises(ConflictError):
        await service.attach_logo("seller-1", shop.id, "someone-elses-file")
    with pytest.raises(ForbiddenError):
        await service.create_logo_upload_session("intruder", shop.id, "a.png", "image/png", 10)
    for files in (Files(purpose="diddishop_product_image"), Files(mime="application/pdf")):
        other, other_shop = await _service(files)
        session = await other.create_logo_upload_session("seller-1", other_shop.id, "a.png", "image/png", 10)
        with pytest.raises(ConflictError):
            await other.attach_logo("seller-1", other_shop.id, session["file_id"])


@pytest.mark.asyncio
async def test_a_shop_without_a_reachable_logo_is_still_served_and_the_address_is_remembered():
    files = Files()
    service, shop = await _service(files)
    session = await service.create_logo_upload_session("seller-1", shop.id, "logo.png", "image/png", 1000)
    await service.attach_logo("seller-1", shop.id, session["file_id"])
    await get_shop(shop.id, None, service)
    await get_shop(shop.id, None, service)
    assert files.urls == 1  # a public address does not change: asked once

    broken, broken_shop = await _service(Files(public_fails=True))
    session = await broken.create_logo_upload_session("seller-1", broken_shop.id, "logo.png", "image/png", 1000)
    await broken.attach_logo("seller-1", broken_shop.id, session["file_id"])
    assert (await get_shop(broken_shop.id, None, broken))["logo_url"] is None


def test_the_response_helper_hides_private_fields_by_default():
    from app_base.modules.shops.domain.entities import Shop

    shop = Shop("s1", "owner", "Name", "Addr", 1.0, 2.0, description="d", city="c")
    assert PRIVATE.isdisjoint(k for k, v in shop_response(shop).items() if v is not None)
    assert shop_response(shop, private=True)["owner_id"] == "owner"
