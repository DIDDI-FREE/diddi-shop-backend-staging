"""Ticket 670: the operator lists shops and reads one shop sheet."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app_base.core.auth_deps import Actor, current_actor
from app_base.core.errors import NotFoundError
from app_base.core.settings import Settings
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository
from app_base.modules.shops.presentation.router import admin_router


async def _client(actor_type="admin"):
    repository = InMemoryShopRepository()
    service = ShopService(repository)
    cafe = await service.create("owner-1", "Café Douala", "Rue 1", 4.0, 9.7, city="Douala")
    await service.create("owner-2", "Librairie Yaoundé", "Rue 2", 3.8, 11.5, city="Yaoundé")
    app = FastAPI()
    app.include_router(admin_router)
    app.state.shop_service = service
    app.state.settings = Settings(environment="staging")
    app.dependency_overrides[current_actor] = lambda: Actor("operator-1", actor_type)
    return TestClient(app), cafe


@pytest.mark.asyncio
async def test_admin_lists_shops_and_searches_by_name():
    client, cafe = await _client()
    everyone = client.get("/v1/admin/shop/shops").json()["items"]
    assert len(everyone) == 2 and {"shop_id", "name", "status", "owner_id", "city"} <= set(everyone[0])
    found = client.get("/v1/admin/shop/shops?q=café").json()["items"]
    assert [i["shop_id"] for i in found] == [cafe.id]
    assert len(client.get("/v1/admin/shop/shops?limit=1&offset=1").json()["items"]) == 1
    assert client.get("/v1/admin/shop/shops?status=nope").status_code == 422


@pytest.mark.asyncio
async def test_admin_reads_one_shop_sheet_with_its_only_member_the_owner():
    client, cafe = await _client()
    body = client.get(f"/v1/admin/shop/shops/{cafe.id}").json()
    assert body["owner_id"] == "owner-1"
    assert body["members"] == [{"user_id": "owner-1", "role": "owner"}]
    with pytest.raises(NotFoundError):  # main.py turns it into a 404; this small app has no handler
        client.get("/v1/admin/shop/shops/missing")


@pytest.mark.asyncio
async def test_a_plain_user_cannot_list_shops():
    client, _cafe = await _client("user")
    assert client.get("/v1/admin/shop/shops").status_code == 403
