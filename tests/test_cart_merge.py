"""V3: at login the cart kept on the device is folded into the account's, safely and without failing as a whole."""

import pytest
from fastapi.testclient import TestClient

from app_base.main import app
from app_base.modules.cart.application.use_cases import CartService
from app_base.modules.cart.domain.entities import CartLine
from app_base.modules.cart.infra.repositories import InMemoryCartRepository
from app_base.modules.catalog.domain.entities import Product, ProductKind, ProductStatus
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.library.domain.entities import Entitlement
from app_base.modules.library.infra.repositories import InMemoryEntitlementRepository


async def _world():
    products = InMemoryProductRepository()
    for pid, stock, status in [("cup", 5, ProductStatus.PUBLISHED), ("sold-out", 0, ProductStatus.PUBLISHED),
                               ("draft", 5, ProductStatus.DRAFT), ("scarf", 2, ProductStatus.PUBLISHED)]:
        await products.save(Product(pid, "s1", pid, "", 1000, "XOF", stock, "x", [], status))
    await products.save(Product("guide", "s1", "Guide", "", 2000, "XOF", 0, "books", [], ProductStatus.PUBLISHED,
                                kind=ProductKind.DIGITAL, document_file_id="f", document_pages=3, document_sha256="ab" * 32))
    library = InMemoryEntitlementRepository()
    carts = InMemoryCartRepository()
    return CartService(carts, products, library), carts, library


def _quantities(cart):
    return {line.product_id: line.quantity for line in cart.lines}


@pytest.mark.asyncio
async def test_the_larger_quantity_is_kept_and_sending_it_again_changes_nothing():
    service, carts, _library = await _world()
    existing = await carts.get_or_create("buyer")
    existing.lines = [CartLine("cup", "s1", 3), CartLine("scarf", "s1", 1)]

    cart, issues = await service.merge("buyer", [("cup", 2), ("scarf", 2)])
    assert _quantities(cart) == {"cup": 3, "scarf": 2} and issues == []

    again, issues_again = await service.merge("buyer", [("cup", 2), ("scarf", 2)])
    assert _quantities(again) == {"cup": 3, "scarf": 2} and issues_again == []


@pytest.mark.asyncio
async def test_lines_that_cannot_be_kept_are_reported_and_the_others_are_merged():
    service, _carts, library = await _world()
    await library.add(Entitlement("e1", "o1", "guide", "s1", "buyer", "f", 3, "ab" * 32))
    cart, issues = await service.merge("buyer", [
        ("cup", 2), ("ghost", 1), ("draft", 1), ("sold-out", 1), ("scarf", 9), ("guide", 1),
    ])
    assert _quantities(cart) == {"cup": 2, "scarf": 2}  # scarf reduced to the stock
    assert {(i["product_id"], i["reason"]) for i in issues} == {
        ("ghost", "not_found"), ("draft", "unavailable"), ("sold-out", "out_of_stock"),
        ("scarf", "quantity_reduced"), ("guide", "already_owned"),
    }
    assert next(i for i in issues if i["product_id"] == "scarf")["available_quantity"] == 2


@pytest.mark.asyncio
async def test_a_guide_is_added_once_and_a_repeated_line_counts_its_largest_quantity():
    service, _carts, _library = await _world()
    cart, _issues = await service.merge("buyer", [("guide", 4), ("cup", 1), ("cup", 3), ("guide", 1)])
    assert _quantities(cart) == {"guide": 1, "cup": 3}


@pytest.mark.asyncio
async def test_an_empty_device_cart_changes_nothing():
    service, carts, _library = await _world()
    (await carts.get_or_create("buyer")).lines = [CartLine("cup", "s1", 2)]
    cart, issues = await service.merge("buyer", [])
    assert _quantities(cart) == {"cup": 2} and issues == []


def test_the_merge_route_answers_the_cart_and_the_issues_and_needs_a_valid_body():
    with TestClient(app) as client:
        import asyncio

        asyncio.run(app.state.product_repository.save(
            Product("m-cup", "s1", "Cup", "", 1000, "XOF", 5, "x", [], ProductStatus.PUBLISHED)))
        mine = {"X-Actor-Id": "merge-buyer"}
        body = {"lines": [{"product_id": "m-cup", "quantity": 2}, {"product_id": "ghost", "quantity": 1}],
                "anonymous_id": "3f2b8c1e-aaaa-bbbb-cccc-1234567890ab"}

        first = client.post("/v1/cart/merge", json=body, headers=mine).json()
        second = client.post("/v1/cart/merge", json=body, headers=mine).json()

        assert first == second
        assert [(line["product_id"], line["quantity"]) for line in first["cart"]["lines"]] == [("m-cup", 2)]
        assert first["cart"]["subtotal_minor"] == 2000
        assert first["issues"] == [{"product_id": "ghost", "reason": "not_found", "available_quantity": None}]
        assert client.get("/v1/cart", headers=mine).json()["line_count"] == 1
        too_many = {"lines": [{"product_id": f"p{i}", "quantity": 1} for i in range(51)]}
        assert client.post("/v1/cart/merge", json=too_many, headers=mine).status_code == 422
        assert client.post("/v1/cart/merge", json={"lines": [], "anonymous_id": "bad id!"}, headers=mine).status_code == 422
        assert client.post("/v1/cart/merge", json={"lines": [{"product_id": "m-cup", "quantity": 0}]}, headers=mine).status_code == 422
