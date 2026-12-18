from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app_base.core.api_contracts import (
    ShopListResponse,
    ShopResponse,
    UploadSessionResponse,
    shop_response,
)
from app_base.core.auth_deps import Actor, current_actor, optional_actor
from app_base.core.public_limits import public_rate_limit
from app_base.modules.admin.presentation.router import admin_actor
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.domain.entities import Shop
from app_base.modules.shops.presentation.schemas import (
    AttachShopLogoRequest,
    CreateLogoUploadSessionRequest,
    CreateShopRequest,
    UpdateShopRequest,
)

router = APIRouter(prefix="/v1/shops", tags=["shops"])

admin_router = APIRouter(prefix="/v1/admin/shop/shops", tags=["admin-shop"])

_OPERATORS = {"admin", "support", "service"}


class AdminShopResponse(BaseModel):
    shop_id: str
    name: str
    status: str
    owner_id: str
    city: str


class AdminShopListResponse(BaseModel):
    items: list[AdminShopResponse]


class AdminShopSheetResponse(AdminShopResponse):
    # Shop knows one owner per shop and no other member: nobody else acts for a shop.
    members: list[dict]


def _admin_shop(shop: Shop) -> dict:
    return {"shop_id": shop.id, "name": shop.name, "status": shop.status.value, "owner_id": shop.owner_id, "city": shop.city}


def shop_service(request: Request) -> ShopService:
    return request.app.state.shop_service


async def _own_view(shop: Shop, service: ShopService) -> dict:
    """What the owner sees: the public page plus the pickup address and coordinates."""
    return shop_response(shop, private=True, logo_url=await service.logo_url(shop))


@router.post("", response_model=ShopResponse)
async def create_shop(body: CreateShopRequest, actor: Actor = Depends(current_actor), service: ShopService = Depends(shop_service)):
    shop = await service.create(
        actor.subject, body.name, body.pickup_address, body.pickup_latitude, body.pickup_longitude,
        description=body.description, city=body.city,
    )
    return await _own_view(shop, service)


@router.get("/mine", response_model=ShopListResponse)
async def list_my_shops(actor: Actor = Depends(current_actor), service: ShopService = Depends(shop_service)):
    return {"items": [await _own_view(shop, service) for shop in await service.list_for_owner(actor.subject)]}


@router.patch("/{shop_id}", response_model=ShopResponse)
async def update_shop(
    shop_id: str,
    body: UpdateShopRequest,
    actor: Actor = Depends(current_actor),
    service: ShopService = Depends(shop_service),
):
    return await _own_view(await service.update(shop_id, actor.subject, **body.model_dump(exclude_unset=True)), service)


@router.post("/{shop_id}/logo/upload-session", response_model=UploadSessionResponse)
async def create_logo_upload_session(
    shop_id: str,
    body: CreateLogoUploadSessionRequest,
    actor: Actor = Depends(current_actor),
    service: ShopService = Depends(shop_service),
):
    return await service.create_logo_upload_session(actor.subject, shop_id, **body.model_dump())


@router.post("/{shop_id}/logo", response_model=ShopResponse)
async def attach_shop_logo(
    shop_id: str,
    body: AttachShopLogoRequest,
    actor: Actor = Depends(current_actor),
    service: ShopService = Depends(shop_service),
):
    return await _own_view(await service.attach_logo(actor.subject, shop_id, body.file_id), service)


@router.get("/{shop_id}", response_model=ShopResponse, dependencies=[Depends(public_rate_limit)])
async def get_shop(
    shop_id: str,
    actor: Actor | None = Depends(optional_actor),
    service: ShopService = Depends(shop_service),
):
    """Open to everyone. Only the owner and the operators also receive the pickup address and the owner."""
    shop = await service.get_public(shop_id)
    private = actor is not None and (actor.subject == shop.owner_id or actor.actor_type in _OPERATORS)
    return shop_response(shop, private=private, logo_url=await service.logo_url(shop))


@admin_router.get("", response_model=AdminShopListResponse)
async def admin_list_shops(
    q: str | None = Query(default=None, max_length=120),
    status: Literal["active", "suspended"] | None = Query(default=None),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _actor: Actor = Depends(admin_actor),
    service: ShopService = Depends(shop_service),
):
    return {"items": [_admin_shop(shop) for shop in await service.list_all(q, status, limit, offset)]}


@admin_router.get("/{shop_id}", response_model=AdminShopSheetResponse)
async def admin_read_shop(shop_id: str, _actor: Actor = Depends(admin_actor), service: ShopService = Depends(shop_service)):
    shop = await service.get(shop_id)
    return {**_admin_shop(shop), "members": [{"user_id": shop.owner_id, "role": "owner"}]}
