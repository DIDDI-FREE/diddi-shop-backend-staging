import base64
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app_base.core.api_contracts import (
    CategoryListResponse,
    ProductListResponse,
    ProductPhotoListResponse,
    ProductResponse,
    UploadSessionResponse,
    product_response,
)
from app_base.core.public_limits import public_rate_limit
from app_base.core.auth_deps import Actor, current_actor, optional_actor
from app_base.modules.catalog.application.documents import DigitalDocumentService
from app_base.modules.catalog.application.use_cases import CatalogService
from app_base.modules.catalog.domain.entities import PRODUCT_CATEGORIES
from app_base.modules.catalog.presentation.schemas import (
    AttachProductDocumentRequest,
    AttachProductPhotoRequest,
    CreateDocumentUploadSessionRequest,
    CreatePhotoUploadSessionRequest,
    CreateProductRequest,
    UpdateProductRequest,
)

router = APIRouter(prefix="/v1/catalog", tags=["catalog"])

_OPERATORS = {"admin", "support", "service"}


def _viewer(actor: Actor | None) -> tuple[str | None, bool]:
    if actor is None:
        return None, False
    return actor.subject, actor.actor_type in _OPERATORS


def _page(products: list, limit: int, cursor: str | None) -> tuple[list, str | None]:
    """Stable id-ordered page; the cursor is the opaque id of the last item."""
    ordered = sorted(products, key=lambda product: product.id)
    if cursor is not None:
        try:
            after = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True).decode()
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=422, detail="invalid catalog cursor") from exc
        ordered = [product for product in ordered if product.id > after]
    page = ordered[:limit]
    next_cursor = None
    if len(ordered) > limit:
        next_cursor = base64.urlsafe_b64encode(page[-1].id.encode()).decode().rstrip("=")
    return page, next_cursor


def catalog_service(request: Request) -> CatalogService:
    return request.app.state.catalog_service


def document_service(request: Request) -> DigitalDocumentService:
    return request.app.state.digital_document_service


@router.get("/categories", response_model=CategoryListResponse)
async def list_categories():
    return {"items": [{"code": code, "name": name} for code, name in PRODUCT_CATEGORIES]}


@router.post("/shops/{shop_id}/products", response_model=ProductResponse)
async def create_product(shop_id: str, body: CreateProductRequest, actor: Actor = Depends(current_actor), service: CatalogService = Depends(catalog_service)):
    return product_response(await service.create(actor.subject, shop_id, **body.model_dump()))


@router.get("/products", response_model=ProductListResponse, dependencies=[Depends(public_rate_limit)])
async def list_products(
    category: str | None = Query(default=None),
    kind: Literal["physical", "digital"] | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=100),
    cursor: str | None = Query(default=None),
    service: CatalogService = Depends(catalog_service),
):
    products, next_cursor = _page(await service.list_published(category=category, search=search, kind=kind), limit, cursor)
    photos = await service.photo_entries(products)
    return {
        "items": [product_response(p, [url for _fid, url in photos[p.id]]) for p in products],
        "next_cursor": next_cursor,
    }


@router.get("/shops/{shop_id}/products", response_model=ProductListResponse, dependencies=[Depends(public_rate_limit)])
async def list_shop_products(
    shop_id: str,
    category: str | None = Query(default=None),
    kind: Literal["physical", "digital"] | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=100),
    cursor: str | None = Query(default=None),
    service: CatalogService = Depends(catalog_service),
):
    products, next_cursor = _page(
        await service.list_published(shop_id=shop_id, category=category, search=search, kind=kind), limit, cursor,
    )
    photos = await service.photo_entries(products)
    return {
        "items": [product_response(p, [url for _fid, url in photos[p.id]]) for p in products],
        "next_cursor": next_cursor,
    }


@router.get("/my-products", response_model=ProductListResponse)
async def list_my_products(
    shop_id: str | None = Query(default=None),
    actor: Actor = Depends(current_actor),
    service: CatalogService = Depends(catalog_service),
):
    products = await service.list_for_owner(actor.subject, shop_id)
    return {"items": [product_response(product, await service.photo_urls(product)) for product in products]}


@router.post("/products/{product_id}/publish", response_model=ProductResponse)
async def publish_product(product_id: str, actor: Actor = Depends(current_actor), service: CatalogService = Depends(catalog_service)):
    return product_response(await service.publish(actor.subject, product_id))


@router.post("/products/{product_id}/pause", response_model=ProductResponse)
async def pause_product(product_id: str, actor: Actor = Depends(current_actor), service: CatalogService = Depends(catalog_service)):
    return product_response(await service.pause(actor.subject, product_id))


@router.post("/products/{product_id}/retire", response_model=ProductResponse)
async def retire_product(product_id: str, actor: Actor = Depends(current_actor), service: CatalogService = Depends(catalog_service)):
    return product_response(await service.retire(actor.subject, product_id))


@router.patch("/products/{product_id}", response_model=ProductResponse)
async def update_product(
    product_id: str,
    body: UpdateProductRequest,
    actor: Actor = Depends(current_actor),
    service: CatalogService = Depends(catalog_service),
):
    return product_response(await service.update(actor.subject, product_id, **body.model_dump(exclude_unset=True)))


@router.post("/products/{product_id}/photos/upload-session", response_model=UploadSessionResponse)
async def create_photo_upload_session(
    product_id: str,
    body: CreatePhotoUploadSessionRequest,
    actor: Actor = Depends(current_actor),
    service: CatalogService = Depends(catalog_service),
):
    return await service.create_photo_upload_session(actor.subject, product_id, **body.model_dump())


@router.post("/products/{product_id}/photos", response_model=ProductResponse)
async def attach_product_photo(
    product_id: str,
    body: AttachProductPhotoRequest,
    actor: Actor = Depends(current_actor),
    service: CatalogService = Depends(catalog_service),
):
    return product_response(await service.add_photo(actor.subject, product_id, body.file_id))


@router.post("/products/{product_id}/document/upload-session", response_model=UploadSessionResponse)
async def create_document_upload_session(
    product_id: str,
    body: CreateDocumentUploadSessionRequest,
    actor: Actor = Depends(current_actor),
    service: DigitalDocumentService = Depends(document_service),
):
    return await service.create_upload_session(actor.subject, product_id, body.filename, body.size_bytes)


@router.post("/products/{product_id}/document", response_model=ProductResponse)
async def attach_product_document(
    product_id: str,
    body: AttachProductDocumentRequest,
    actor: Actor = Depends(current_actor),
    service: DigitalDocumentService = Depends(document_service),
):
    return product_response(await service.attach(actor.subject, product_id, body.file_id))


@router.get("/products/{product_id}/photos", response_model=ProductPhotoListResponse, dependencies=[Depends(public_rate_limit)])
async def get_product_photos(
    product_id: str,
    actor: Actor | None = Depends(optional_actor),
    service: CatalogService = Depends(catalog_service),
):
    product = await service.get_visible(product_id, *_viewer(actor))
    entries = (await service.photo_entries([product]))[product.id]
    return {"items": [{"file_id": file_id, "url": url} for file_id, url in entries]}


@router.get("/products/{product_id}", response_model=ProductResponse, dependencies=[Depends(public_rate_limit)])
async def get_product(
    product_id: str,
    actor: Actor | None = Depends(optional_actor),
    service: CatalogService = Depends(catalog_service),
):
    product = await service.get_visible(product_id, *_viewer(actor))
    return product_response(product, await service.photo_urls(product))
