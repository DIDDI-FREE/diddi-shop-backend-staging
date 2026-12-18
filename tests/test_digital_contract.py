"""What the app is told about digital products: stable codes, cart line fields, and the off switch."""

import pytest

from app_base.core.errors import AlreadyOwnedError, DigitalDisabledError, PdfUnreadableError
from app_base.modules.cart.application.use_cases import CartService
from app_base.modules.cart.infra.repositories import InMemoryCartRepository
from tests.test_digital_products import _attach, _digital, _pdf, _setup


class Library:
    def __init__(self, owned: bool) -> None:
        self.owned = owned

    async def owns(self, buyer_id: str, product_id: str) -> bool:
        return self.owned


async def _published():
    catalog, documents, products, _files = await _setup(_pdf(3))
    product = await _attach(documents, await _digital(catalog))
    await catalog.publish("seller-1", product.id)
    return catalog, products, product


@pytest.mark.asyncio
async def test_a_cart_line_says_it_is_digital_and_how_many_pages():
    _catalog, products, product = await _published()
    cart = CartService(InMemoryCartRepository(), products)
    await cart.add("buyer-1", product.id, 1)
    _cart, lines, _shops = await cart.details("buyer-1")
    assert (lines[0]["kind"], lines[0]["page_count"]) == ("digital", 3)


@pytest.mark.asyncio
async def test_an_owned_product_is_refused_with_its_own_code():
    _catalog, products, product = await _published()
    cart = CartService(InMemoryCartRepository(), products, Library(True))
    with pytest.raises(AlreadyOwnedError) as refused:
        await cart.add("buyer-1", product.id, 1)
    assert (refused.value.code, refused.value.status_code) == ("ALREADY_OWNED", 409)


@pytest.mark.asyncio
async def test_nothing_digital_is_sold_when_the_switch_is_off():
    catalog, products, product = await _published()
    cart = CartService(InMemoryCartRepository(), products, digital_enabled=False)
    with pytest.raises(DigitalDisabledError):
        await cart.add("buyer-1", product.id, 1)
    _cart, issues = await cart.merge("buyer-1", [(product.id, 1)])
    assert issues == [{"product_id": product.id, "reason": "unavailable"}]
    catalog.digital_enabled = False
    await catalog.pause("seller-1", product.id)
    with pytest.raises(DigitalDisabledError):
        await catalog.publish("seller-1", product.id)


@pytest.mark.asyncio
async def test_an_unreadable_pdf_has_its_own_code():
    catalog, documents, _products, _files = await _setup(b"%PDF-not really")
    with pytest.raises(PdfUnreadableError):
        await _attach(documents, await _digital(catalog))


@pytest.mark.asyncio
async def test_the_catalog_can_be_filtered_by_kind():
    catalog, _products, digital = await _published()
    physical = await catalog.create("seller-1", "s1", "Chaise", "", 5000, 3, "books", [])
    await catalog.publish("seller-1", physical.id)
    ids = lambda items: {p.id for p in items}  # noqa: E731
    assert ids(await catalog.list_published(kind="digital")) == {digital.id}
    assert ids(await catalog.list_published(kind="physical")) == {physical.id}
    assert ids(await catalog.list_published()) == {digital.id, physical.id}
