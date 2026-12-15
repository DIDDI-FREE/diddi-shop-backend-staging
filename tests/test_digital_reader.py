"""Digital products, lot 3: the buyer reads watermarked page images, never the PDF."""

import asyncio
import io

from hashlib import sha256

import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app_base.core.errors import ConflictError, NotFoundError, RateLimitedError
from app_base.main import app
from app_base.modules.catalog.domain.entities import Product, ProductKind, ProductStatus
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.checkout.application.checkout_service import _mask_phone
from app_base.modules.library.application.reader import PageRateLimiter, ReaderService
from app_base.modules.library.domain.entities import Entitlement, EntitlementStatus
from app_base.modules.library.infra.document_store import DiskDocumentStore
from app_base.modules.library.infra.page_renderer import PdfiumPageRenderer
from app_base.modules.library.infra.repositories import InMemoryEntitlementRepository
from app_base.modules.orders.domain.entities import Order, OrderKind
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository


def _pdf(pages: int = 3) -> bytes:
    document = pdfium.PdfDocument.new()
    for _ in range(pages):
        document.new_page(595, 842)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


PDF = _pdf()
DIGEST = sha256(PDF).hexdigest()


class Store:
    def __init__(self, path):
        self.path = path

    async def path_for(self, entitlement):
        return self.path


class Renderer:
    def __init__(self):
        self.calls = []

    async def render(self, path, page_index, watermark):
        self.calls.append((page_index, watermark))
        return b"image-bytes"


def _entitlement(**changes) -> Entitlement:
    values = dict(id="e1", order_id="order-12345678", product_id="guide", shop_id="s1", buyer_id="buyer",
                  document_file_id="secret-file", document_pages=3, document_sha256=DIGEST)
    return Entitlement(**{**values, **changes})


async def _reader(tmp_path, *, limit=100, **entitlement_changes):
    path = tmp_path / "doc.pdf"
    path.write_bytes(PDF)
    entitlements, orders, products = InMemoryEntitlementRepository(), InMemoryOrderRepository(), InMemoryProductRepository()
    await entitlements.add(_entitlement(**entitlement_changes))
    order = Order("order-12345678", "s1", "c1", 2000, kind=OrderKind.DIGITAL)
    order.metadata["watermark"] = "+22507****00"
    await orders.create(order)
    await products.save(Product("guide", "s1", "Guide", "", 2000, "XOF", 0, "books", [], ProductStatus.PUBLISHED,
                                kind=ProductKind.DIGITAL))
    renderer = Renderer()
    service = ReaderService(entitlements, orders, products, Store(path), renderer, PageRateLimiter(limit))
    return service, renderer, entitlements


@pytest.mark.asyncio
async def test_the_buyer_gets_a_page_with_a_watermark_that_names_the_purchase(tmp_path):
    service, renderer, entitlements = await _reader(tmp_path)
    assert await service.page("e1", 2, "buyer") == b"image-bytes"
    index, watermark = renderer.calls[0]
    assert index == 1 and "+22507****00" in watermark[0] and "order-12" in watermark[1]
    entitlement = await entitlements.get("e1")
    assert entitlement.pages_read == 1 and entitlement.first_read_at is not None
    assert [item["title"] for item in await service.library("buyer")] == ["Guide"]


@pytest.mark.asyncio
async def test_a_stranger_a_refunded_buyer_and_a_missing_page_all_look_missing(tmp_path):
    service, _renderer, _entitlements = await _reader(tmp_path)
    with pytest.raises(NotFoundError):
        await service.page("e1", 1, "stranger")
    for page in (0, 4):
        with pytest.raises(NotFoundError):
            await service.page("e1", page, "buyer")
    revoked, _r, _e = await _reader(tmp_path, status=EntitlementStatus.REVOKED)
    with pytest.raises(NotFoundError):
        await revoked.page("e1", 1, "buyer")
    assert await revoked.library("buyer") == []


@pytest.mark.asyncio
async def test_support_reads_without_counting_as_the_buyer_reading(tmp_path):
    service, _renderer, entitlements = await _reader(tmp_path, status=EntitlementStatus.REVOKED)
    await service.page("e1", 1, "agent", privileged=True)
    assert (await entitlements.get("e1")).pages_read == 0


@pytest.mark.asyncio
async def test_pages_are_limited_per_minute_for_each_reader(tmp_path):
    service, _renderer, _entitlements = await _reader(tmp_path, limit=2)
    await service.page("e1", 1, "buyer")
    await service.page("e1", 2, "buyer")
    with pytest.raises(RateLimitedError):
        await service.page("e1", 3, "buyer")


def test_the_limiter_forgets_after_a_minute():
    now = [0.0]
    limiter = PageRateLimiter(1, clock=lambda: now[0])
    assert limiter.allow("a") and not limiter.allow("a") and limiter.allow("b")
    now[0] = 61
    assert limiter.allow("a")


class Files:
    def __init__(self, content):
        self.content, self.downloads = content, 0

    async def download(self, file_id, max_bytes):
        self.downloads += 1
        await asyncio.sleep(0.01)
        return self.content


@pytest.mark.asyncio
async def test_the_document_is_fetched_once_and_must_be_the_one_that_was_sold(tmp_path):
    files = Files(PDF)
    store = DiskDocumentStore(tmp_path / "cache", files)
    paths = await asyncio.gather(*(store.path_for(_entitlement()) for _ in range(4)))
    assert files.downloads == 1 and len(set(paths)) == 1 and paths[0].read_bytes() == PDF
    other = DiskDocumentStore(tmp_path / "other", Files(PDF + b" changed"))
    with pytest.raises(ConflictError):
        await other.path_for(_entitlement())
    assert not (tmp_path / "other").exists() or not list((tmp_path / "other").iterdir())


@pytest.mark.asyncio
async def test_a_page_is_a_bounded_watermarked_image_not_the_pdf(tmp_path):
    path = tmp_path / "doc.pdf"
    path.write_bytes(PDF)
    renderer = PdfiumPageRenderer(max_side_px=900)
    plain = await renderer.render(path, 0, [])
    marked = await renderer.render(path, 0, ["+22507****00", "DiddiShop order-12 2026-12-15"])
    image = Image.open(io.BytesIO(marked))
    assert image.format == "WEBP" and max(image.size) <= 900 and not marked.startswith(b"%PDF")
    assert plain != marked  # the watermark is on the page
    with pytest.raises(Exception):  # noqa: B017 - a page that does not exist
        await renderer.render(path, 9, [])


def test_the_phone_is_masked_in_the_watermark():
    assert _mask_phone("+2250700000000") == "+22507****00" and _mask_phone("123") == "buyer"


def test_the_reader_routes_serve_images_with_no_cache_and_hide_other_buyers_documents(tmp_path):
    path = tmp_path / "doc.pdf"
    path.write_bytes(PDF)
    with TestClient(app) as client:
        state = app.state
        asyncio.run(state.entitlement_repository.add(_entitlement(id="route-e1", order_id="route-o1")))
        asyncio.run(state.product_repository.save(Product(
            "guide", "s1", "Guide", "", 2000, "XOF", 0, "books", [], ProductStatus.PUBLISHED, kind=ProductKind.DIGITAL)))
        state.reader_service.store = Store(path)
        mine = {"X-Actor-Id": "buyer"}

        listing = client.get("/v1/me/library", headers=mine).json()["items"]
        assert [(i["id"], i["title"], i["page_count"]) for i in listing] == [("route-e1", "Guide", 3)]
        assert "secret-file" not in str(listing)

        page = client.get("/v1/library/route-e1/pages/1", headers=mine)
        assert page.status_code == 200 and page.headers["content-type"] == "image/webp"
        assert page.headers["cache-control"] == "no-store, private"
        assert page.content[:4] == b"RIFF" and b"%PDF" not in page.content[:1024]

        assert client.get("/v1/library/route-e1/pages/1", headers={"X-Actor-Id": "other"}).status_code == 404
        assert client.get("/v1/library/route-e1/pages/9", headers=mine).status_code == 404
        assert client.get("/v1/library/route-e1", headers=mine).json()["page_count"] == 3
