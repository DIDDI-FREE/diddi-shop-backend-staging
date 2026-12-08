"""Ticket 250: ownership 403, unknown product 404, drafts hidden, catalogue pages."""
import httpx
import pytest
from fastapi import FastAPI, HTTPException

from app_base.core.auth_deps import Actor, current_actor, optional_actor
from app_base.core.errors import DiddiShopError, ForbiddenError, NotFoundError
from app_base.main import handle_domain_error, handle_http_error
from app_base.modules.cart.application.use_cases import CartService
from app_base.modules.cart.infra.repositories import InMemoryCartRepository
from app_base.modules.catalog.application.use_cases import CatalogService
from app_base.modules.catalog.domain.entities import Product, ProductStatus
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.catalog.presentation.router import router as catalog_router
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository


async def _setup():
    shops, products = InMemoryShopRepository(), InMemoryProductRepository()
    shop = await ShopService(shops).create("seller-A", "A", "Pickup", 3.8, 11.5)
    catalog = CatalogService(products, shops)
    return shops, products, shop, catalog


@pytest.mark.asyncio
async def test_other_sellers_product_and_shop_actions_are_forbidden():
    _, _, shop, catalog = await _setup()
    product = await catalog.create("seller-A", shop.id, "x", "", 100, 1, "books", [])
    for call in (
        catalog.publish("seller-B", product.id),
        catalog.update("seller-B", product.id, stock=3),
        catalog.create("seller-B", shop.id, "y", "", 100, 1, "books", []),
    ):
        with pytest.raises(ForbiddenError):
            await call


@pytest.mark.asyncio
async def test_cart_unknown_product_is_not_found_but_unpublished_stays_conflict():
    _, products, shop, _ = await _setup()
    await products.save(Product("draft", shop.id, "d", "", 100, "XOF", 1, "x", [], ProductStatus.DRAFT))
    cart = CartService(InMemoryCartRepository(), products)
    with pytest.raises(NotFoundError):
        await cart.add("buyer", "missing", 1)
    with pytest.raises(DiddiShopError) as error:
        await cart.add("buyer", "draft", 1)
    assert error.value.status_code == 409
    with pytest.raises(NotFoundError):
        await cart.remove("buyer", "missing")


def _app(catalog, actor=None):
    app = FastAPI()
    app.include_router(catalog_router)
    app.add_exception_handler(DiddiShopError, handle_domain_error)
    app.add_exception_handler(HTTPException, handle_http_error)
    app.state.catalog_service = catalog
    from types import SimpleNamespace
    app.state.settings = SimpleNamespace(environment="staging")
    app.dependency_overrides[optional_actor] = lambda: actor
    app.dependency_overrides[current_actor] = lambda: actor
    return app


async def _get(app, path):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="https://shop.test") as client:
        return await client.get(path)


@pytest.mark.asyncio
async def test_draft_is_hidden_from_anonymous_and_strangers_but_visible_to_its_owner():
    _, products, shop, catalog = await _setup()
    await products.save(Product("p1", shop.id, "d", "", 100, "XOF", 1, "x", [], ProductStatus.DRAFT))
    assert (await _get(_app(catalog, None), "/v1/catalog/products/p1")).status_code == 404
    assert (await _get(_app(catalog, Actor("seller-B", "user")), "/v1/catalog/products/p1")).status_code == 404
    assert (await _get(_app(catalog, Actor("seller-B", "user")), "/v1/catalog/products/p1/photos")).status_code == 404
    assert (await _get(_app(catalog, Actor("seller-A", "user")), "/v1/catalog/products/p1")).status_code == 200
    assert (await _get(_app(catalog, Actor("op", "admin")), "/v1/catalog/products/p1")).status_code == 200


@pytest.mark.asyncio
async def test_published_product_stays_public():
    _, products, shop, catalog = await _setup()
    await products.save(Product("p1", shop.id, "d", "", 100, "XOF", 1, "x", [], ProductStatus.PUBLISHED))
    assert (await _get(_app(catalog, None), "/v1/catalog/products/p1")).status_code == 200


@pytest.mark.asyncio
async def test_catalogue_lists_are_paged_with_a_cursor():
    _, products, shop, catalog = await _setup()
    for index in range(5):
        await products.save(Product(f"p{index}", shop.id, "t", "", 100, "XOF", 1, "x", [], ProductStatus.PUBLISHED))
    app = _app(catalog)
    for base in ("/v1/catalog/products", f"/v1/catalog/shops/{shop.id}/products"):
        seen, cursor = [], None
        for _ in range(5):
            url = f"{base}?limit=2" + (f"&cursor={cursor}" if cursor else "")
            body = (await _get(app, url)).json()
            assert len(body["items"]) <= 2
            seen += [item["id"] for item in body["items"]]
            cursor = body["next_cursor"]
            if cursor is None:
                break
        assert seen == [f"p{index}" for index in range(5)]
    assert (await _get(app, "/v1/catalog/products?cursor=%%%")).status_code == 422
    assert (await _get(app, "/v1/catalog/products?limit=101")).status_code == 422
