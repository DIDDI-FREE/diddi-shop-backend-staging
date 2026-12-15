from pydantic import BaseModel, Field, field_validator, model_validator

from app_base.modules.catalog.domain.entities import (
    ALLOWED_PRODUCT_IMAGE_MIME_TYPES,
    MAX_DOCUMENT_BYTES,
    MAX_PRODUCT_PHOTOS,
    ProductKind,
)
from app_base.shared_kernel.money import XofAmount


class CreateProductRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    price_minor: XofAmount = Field(ge=0)
    stock: int | None = Field(default=None, ge=0)  # required for a physical product
    category: str = Field(min_length=1, max_length=120)
    photo_file_ids: list[str] = Field(default_factory=list, max_length=MAX_PRODUCT_PHOTOS)
    kind: ProductKind = ProductKind.PHYSICAL

    @model_validator(mode="after")
    def physical_needs_stock(self) -> "CreateProductRequest":
        if self.kind == ProductKind.PHYSICAL and self.stock is None:
            raise ValueError("stock is required for a physical product")
        return self


class UpdateProductRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    price_minor: XofAmount | None = Field(default=None, ge=0)
    stock: int | None = Field(default=None, ge=0)
    category: str | None = Field(default=None, min_length=1, max_length=120)


class AttachProductPhotoRequest(BaseModel):
    file_id: str = Field(min_length=1, max_length=200)


class CreatePhotoUploadSessionRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=120)
    size_bytes: int = Field(gt=0, le=10 * 1024 * 1024)

    @field_validator("content_type")
    @classmethod
    def validate_content_type(cls, value: str) -> str:
        if value not in ALLOWED_PRODUCT_IMAGE_MIME_TYPES:
            raise ValueError("content_type must be image/jpeg, image/png or image/webp")
        return value


class CreateDocumentUploadSessionRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0, le=MAX_DOCUMENT_BYTES)


class AttachProductDocumentRequest(BaseModel):
    file_id: str = Field(min_length=1, max_length=200)
