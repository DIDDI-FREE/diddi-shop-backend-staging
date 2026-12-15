from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from app_base.shared_kernel.currency import require_xof


class ProductKind(StrEnum):
    PHYSICAL = "physical"
    DIGITAL = "digital"  # a PDF read online, never downloaded


class ProductStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    PAUSED = "paused"
    RETIRED = "retired"


PRODUCT_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("fashion", "Mode"),
    ("beauty", "Beauté"),
    ("home", "Maison"),
    ("electronics", "Électronique"),
    ("food", "Alimentation"),
    ("books", "Livres"),
    ("sports", "Sports"),
    ("services", "Services"),
    ("other", "Autre"),
)

DIGITAL_DOCUMENT_PURPOSE = "diddishop_digital_document"
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_DOCUMENT_PAGES = 500
MAX_PRODUCT_PHOTOS = 8
# Upload sessions kept per product while waiting for the photo to be attached.
MAX_PENDING_PHOTO_UPLOADS = 16
ALLOWED_PRODUCT_IMAGE_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})


@dataclass
class Product:
    id: str
    shop_id: str
    title: str
    description: str
    price_minor: int
    currency: str
    stock: int
    category: str
    photo_file_ids: list[str]
    status: ProductStatus = ProductStatus.DRAFT
    # File ids DiddiFiles issued for this product's upload sessions, not yet attached.
    pending_photo_file_ids: list[str] = field(default_factory=list)
    kind: ProductKind = ProductKind.PHYSICAL  # never changes after creation
    # The document of a digital product. Its file id never leaves Shop.
    document_file_id: str | None = None
    document_pages: int | None = None
    document_size_bytes: int | None = None
    document_sha256: str | None = None
    pending_document_file_ids: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        require_xof(self.currency)
        self.kind = ProductKind(self.kind)


class ProductRepository(Protocol):
    async def save(self, product: Product) -> None: ...
    async def get(self, product_id: str) -> Product | None: ...
    async def list_published(
        self,
        shop_id: str | None = None,
        category: str | None = None,
        search: str | None = None,
    ) -> list[Product]: ...
    async def list_for_shop(self, shop_id: str) -> list[Product]: ...
    async def apply_stock(self, product_id: str, delta: int, operation_id: str) -> Product: ...
