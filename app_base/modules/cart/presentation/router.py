from fastapi import APIRouter, Depends, Request

from app_base.core.api_contracts import CartResponse, MergeCartResponse, cart_response
from app_base.core.auth_deps import Actor, current_actor
from app_base.modules.cart.application.use_cases import CartService
from app_base.modules.cart.presentation.schemas import (
    AddCartLineRequest,
    MergeCartRequest,
    SetCartLineQuantityRequest,
)

router = APIRouter(prefix="/v1/cart", tags=["cart"])


def cart_service(request: Request) -> CartService:
    return request.app.state.cart_service


@router.get("", response_model=CartResponse)
async def get_cart(actor: Actor = Depends(current_actor), service: CartService = Depends(cart_service)):
    cart, details, shop_subtotals = await service.details(actor.subject)
    return cart_response(cart, details, shop_subtotals)


@router.post("/merge", response_model=MergeCartResponse)
async def merge_cart(body: MergeCartRequest, actor: Actor = Depends(current_actor), service: CartService = Depends(cart_service)):
    """At login: fold the cart kept on the device into the account's. Safe to send again."""
    _cart, issues = await service.merge(actor.subject, [(line.product_id, line.quantity) for line in body.lines])
    cart, details, shop_subtotals = await service.details(actor.subject)
    return {"cart": cart_response(cart, details, shop_subtotals), "issues": issues}


@router.post("/lines", response_model=CartResponse)
async def add_line(body: AddCartLineRequest, actor: Actor = Depends(current_actor), service: CartService = Depends(cart_service)):
    await service.add(actor.subject, body.product_id, body.quantity)
    cart, details, shop_subtotals = await service.details(actor.subject)
    return cart_response(cart, details, shop_subtotals)


@router.delete("/lines/{product_id}", response_model=CartResponse)
async def remove_line(product_id: str, actor: Actor = Depends(current_actor), service: CartService = Depends(cart_service)):
    await service.remove(actor.subject, product_id)
    cart, details, shop_subtotals = await service.details(actor.subject)
    return cart_response(cart, details, shop_subtotals)


@router.patch("/lines/{product_id}", response_model=CartResponse)
async def set_line_quantity(
    product_id: str,
    body: SetCartLineQuantityRequest,
    actor: Actor = Depends(current_actor),
    service: CartService = Depends(cart_service),
):
    await service.set_quantity(actor.subject, product_id, body.quantity)
    cart, details, shop_subtotals = await service.details(actor.subject)
    return cart_response(cart, details, shop_subtotals)
