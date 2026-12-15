"""Digital products, lot 1: a seller creates a PDF product and attaches its protected document."""

import io

import httpx
import pypdfium2 as pdfium
import pytest

from app_base.core.api_contracts import product_response
from app_base.core.errors import ConflictError, ForbiddenError
from app_base.integrations.diddifiles import DiddiFilesAdapter
from app_base.modules.catalog.application.documents import DigitalDocumentService
from app_base.modules.catalog.application.use_cases import CatalogService
from app_base.modules.catalog.domain.entities import MAX_DOCUMENT_BYTES, ProductKind, ProductStatus
from app_base.modules.catalog.infra.pdf_inspector import PdfiumInspector
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.shops.domain.entities import Shop
from app_base.modules.shops.infra.repositories import InMemoryShopRepository


def _pdf(pages: int = 2) -> bytes:
    document = pdfium.PdfDocument.new()
    for _ in range(pages):
        document.new_page(200, 200)
    buffer = io.BytesIO()
    document.save(buffer)
    document.close()
    return buffer.getvalue()


PROTECTED = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n"
    b"3 0 obj<</Filter/Standard/V 1/R 2/P -4/O<" + b"11" * 32 + b">/U<" + b"22" * 32 + b">>>endobj\n"
    b"trailer<</Root 1 0 R/Encrypt 3 0 R/ID[<00><00>]>>\n%%EOF"
)


class Files:
    def __init__(self, content: bytes = b"", purpose: str = "diddishop_digital_document"):
        self.content, self.purpose = content, purpose
        self.sessions: list[dict] = []

    async def create_upload_session(self, payload):
        self.sessions.append(payload)
        return {"file_id": f"file-{len(self.sessions)}", "status": "pending", "upload": {}}

    async def confirm_upload(self, file_id):
        return {}

    async def metadata(self, file_id):
        return {"purpose": self.purpose, "mime_type": "application/pdf", "status": "available"}

    async def download(self, file_id, max_bytes):
        return self.content[: max_bytes + 1]


async def _setup(content: bytes = b"", *, enabled: bool = True, purpose: str = "diddishop_digital_document"):
    shops = InMemoryShopRepository()
    await shops.save(Shop("s1", "seller-1", "Shop", "Douala", 4.0, 9.7))
    products = InMemoryProductRepository()
    files = Files(content, purpose)
    catalog = CatalogService(products, shops, None, digital_enabled=enabled)
    documents = DigitalDocumentService(catalog, files, PdfiumInspector(), enabled=enabled)
    return catalog, documents, products, files


async def _digital(catalog):
    return await catalog.create("seller-1", "s1", "Guide", "", 2000, None, "books", [], kind=ProductKind.DIGITAL)


async def _attach(documents, product):
    session = await documents.create_upload_session("seller-1", product.id, "guide.pdf", 1000)
    return await documents.attach("seller-1", product.id, session["file_id"])


@pytest.mark.asyncio
async def test_a_seller_publishes_a_pdf_product_without_stock():
    catalog, documents, _products, files = await _setup(_pdf(3))
    product = await _digital(catalog)
    assert (product.kind, product.stock) == (ProductKind.DIGITAL, 0)
    with pytest.raises(ConflictError):
        await catalog.publish("seller-1", product.id)  # no document yet

    attached = await _attach(documents, product)

    assert files.sessions[0]["purpose"] == "diddishop_digital_document"
    assert files.sessions[0]["mime_type"] == "application/pdf"
    assert attached.document_pages == 3 and attached.document_sha256
    assert (await catalog.publish("seller-1", product.id)).status == ProductStatus.PUBLISHED
    body = product_response(attached)
    assert (body["kind"], body["page_count"]) == ("digital", 3)
    assert "file-1" not in str(body)


@pytest.mark.asyncio
@pytest.mark.parametrize("content", [b"not a pdf", b"%PDF-1.4 truncated", PROTECTED, b""])
async def test_a_file_that_is_not_a_readable_pdf_is_refused(content):
    catalog, documents, products, _files = await _setup(content)
    product = await _digital(catalog)
    with pytest.raises(ConflictError):
        await _attach(documents, product)
    assert (await products.get(product.id)).document_file_id is None


@pytest.mark.asyncio
async def test_a_file_over_the_limit_is_refused_whatever_size_was_declared():
    catalog, documents, _products, _files = await _setup(_pdf() + b" " * MAX_DOCUMENT_BYTES)
    with pytest.raises(ConflictError):
        await _attach(documents, await _digital(catalog))


@pytest.mark.asyncio
async def test_only_a_file_uploaded_for_this_product_by_its_owner_is_attached():
    catalog, documents, _products, _files = await _setup(_pdf())
    product = await _digital(catalog)
    with pytest.raises(ConflictError):
        await documents.attach("seller-1", product.id, "someone-elses-file")
    with pytest.raises(ForbiddenError):
        await documents.create_upload_session("intruder", product.id, "a.pdf", 10)
    wrong_catalog, wrong_documents, _p, _f = await _setup(_pdf(), purpose="diddishop_product_image")
    with pytest.raises(ConflictError):
        await _attach(wrong_documents, await _digital(wrong_catalog))


@pytest.mark.asyncio
async def test_digital_products_are_off_by_default():
    catalog, documents, _products, _files = await _setup(enabled=False)
    with pytest.raises(ConflictError):
        await _digital(catalog)
    with pytest.raises(ConflictError):
        await documents.create_upload_session("seller-1", "any", "a.pdf", 10)


@pytest.mark.asyncio
async def test_a_physical_product_still_needs_a_stock_and_takes_no_document():
    catalog, documents, _products, _files = await _setup(_pdf())
    with pytest.raises(ValueError):
        await catalog.create("seller-1", "s1", "Cup", "", 500, None, "home", [])
    cup = await catalog.create("seller-1", "s1", "Cup", "", 500, 4, "home", [])
    with pytest.raises(ConflictError):
        await documents.create_upload_session("seller-1", cup.id, "a.pdf", 10)
    digital = await _digital(catalog)
    with pytest.raises(ConflictError):
        await catalog.update("seller-1", digital.id, stock=3)


@pytest.mark.asyncio
async def test_the_file_is_read_through_its_signed_url_and_capped():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.host, "authorization" in request.headers))
        if request.method == "POST":
            return httpx.Response(200, json={"download_url": "https://storage.test/object?signature=x"})
        return httpx.Response(200, content=b"a" * 100)

    adapter = DiddiFilesAdapter(
        base_url="https://files.test", audience="diddifiles", transport=httpx.MockTransport(handler)
    )
    assert await adapter.download("f1", 1000) == b"a" * 100
    assert await adapter.download("f1", 10) == b"a" * 11
    assert seen[1] == ("GET", "storage.test", False)
