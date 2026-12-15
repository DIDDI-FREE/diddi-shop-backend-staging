from fastapi import APIRouter, Depends, Request

from app_base.core.api_contracts import (
    ShopListResponse,
    ShopResponse,
    UploadSessionResponse,
    shop_response,
)
from app_base.core.auth_deps import Actor, current_actor, optional_actor
from app_base.core.public_limits import public_rate_limit
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.domain.entities import Shop
from app_base.modules.shops.presentation.schemas import (
    AttachShopLogoRequest,
    CreateLogoUploadSessionRequest,
    CreateShopRequest,
    UpdateShopRequest,
)

router = APIRouter(prefix="/v1/shops", tags=["shops"])

_OPERATORS = {"admin", "support", "service"}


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
