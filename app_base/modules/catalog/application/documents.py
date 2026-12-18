"""The document of a digital product: upload session, then attachment after reading the real bytes."""

from hashlib import sha256

from app_base.core.errors import ConflictError, DigitalDisabledError, ForbiddenError, PdfUnreadableError
from app_base.modules.catalog.application.file_ports import DocumentFilePort, DocumentInspector
from app_base.modules.catalog.application.use_cases import CatalogService
from app_base.modules.catalog.domain.entities import (
    DIGITAL_DOCUMENT_PURPOSE,
    MAX_DOCUMENT_BYTES,
    MAX_DOCUMENT_PAGES,
    MAX_PENDING_PHOTO_UPLOADS,
    Product,
    ProductKind,
)


class DigitalDocumentService:
    def __init__(
        self, catalog: CatalogService, files: DocumentFilePort, inspector: DocumentInspector, *, enabled: bool
    ) -> None:
        self.catalog = catalog
        self.files = files
        self.inspector = inspector
        self.enabled = enabled

    async def create_upload_session(self, owner_id: str, product_id: str, filename: str, size_bytes: int) -> dict:
        product = await self._owned(owner_id, product_id)
        session = await self.files.create_upload_session({
            "filename": filename,
            "mime_type": "application/pdf",
            "size_bytes": size_bytes,
            "module_owner": "diddishop",
            "purpose": DIGITAL_DOCUMENT_PURPOSE,
            "metadata": {"product_id": product_id},
        })
        file_id = str(session.get("file_id") or "")
        if file_id and file_id not in product.pending_document_file_ids:
            product.pending_document_file_ids.append(file_id)
            del product.pending_document_file_ids[:-MAX_PENDING_PHOTO_UPLOADS]
            await self.catalog.repository.save(product)
        return session

    async def attach(self, owner_id: str, product_id: str, file_id: str) -> Product:
        """DiddiFiles checks neither the declared size nor the type: Shop reads the file itself."""
        product = await self._owned(owner_id, product_id)
        if file_id not in product.pending_document_file_ids:
            raise ConflictError("file was not uploaded for this product")
        await self.files.confirm_upload(file_id)
        metadata = await self.files.metadata(file_id)
        if metadata.get("purpose") != DIGITAL_DOCUMENT_PURPOSE:
            raise ConflictError("file purpose is not a DiddiShop digital document")
        content = await self.files.download(file_id, MAX_DOCUMENT_BYTES)
        if len(content) > MAX_DOCUMENT_BYTES:
            raise ConflictError("the document is larger than 20 MB")
        pages = await self.inspector.page_count(content) if content.startswith(b"%PDF-") else None
        if not pages:
            raise PdfUnreadableError("the file is not a readable PDF without password or protection")
        if pages > MAX_DOCUMENT_PAGES:
            raise ConflictError(f"a document cannot have more than {MAX_DOCUMENT_PAGES} pages")
        # The previous file is kept in DiddiFiles: buyers will keep the version they bought.
        product.document_file_id = file_id
        product.document_pages = pages
        product.document_size_bytes = len(content)
        product.document_sha256 = sha256(content).hexdigest()
        product.pending_document_file_ids.remove(file_id)
        await self.catalog.repository.save(product)
        return product

    async def _owned(self, owner_id: str, product_id: str) -> Product:
        if not self.enabled:
            raise DigitalDisabledError("digital products are not available")
        product = await self.catalog.get(product_id)
        shop = await self.catalog.shops.get(product.shop_id)
        if shop is None or shop.owner_id != owner_id:
            raise ForbiddenError("product ownership invalid")
        if product.kind != ProductKind.DIGITAL:
            raise ConflictError("only a digital product has a document")
        return product
