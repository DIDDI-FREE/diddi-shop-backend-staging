import base64
import binascii

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app_base.core.api_contracts import OrderListResponse, OrderResponse, order_response
from app_base.core.auth_deps import Actor, current_actor
from app_base.core.deps import get_order_service
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus

router = APIRouter(prefix="/v1/orders", tags=["orders"])
seller_router = APIRouter(prefix="/v1/seller/shops/{shop_id}/orders", tags=["orders"])


def _cursor_for(order: dict) -> str:
    raw = f"{order['created_at']}|{order['id']}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[str, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        created_at, order_id = base64.urlsafe_b64decode(padded).decode().split("|", 1)
        return created_at, order_id
    except (ValueError, UnicodeDecodeError, binascii.Error) as exc:
        raise HTTPException(status_code=422, detail="invalid orders cursor") from exc


async def _authorize_order(request: Request, order_id: str, actor: Actor, *, seller_only: bool = False) -> bool:
    """Check the caller may see the order. Returns True when the caller is the shop owner.

    The owner's view carries `seller_earnings`; the buyer's and an operator's never do.
    """
    if actor.actor_type in {"admin", "support", "service"}:
        return False
    order = await request.app.state.order_service.get(order_id)
    shop = await request.app.state.shop_service.get(order.shop_id)
    buyer_id = order.metadata.get("delivery_request", {}).get("customer_user_id")
    if seller_only:
        if actor.subject != shop.owner_id:
            raise HTTPException(status_code=403, detail="seller access required")
        return True
    if actor.subject not in {buyer_id, shop.owner_id}:
        raise HTTPException(status_code=403, detail="order access denied")
    return actor.subject == shop.owner_id


@router.get("", response_model=OrderListResponse)
async def list_my_orders(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    actor: Actor = Depends(current_actor),
    service: OrderService = Depends(get_order_service),
):
    checkouts = await request.app.state.checkout_repository.list_for_customer(actor.subject)
    orders = []
    seen: set[str] = set()
    for checkout in checkouts:
        for order_id in checkout.order_ids:
            if order_id in seen:
                continue
            seen.add(order_id)
            orders.append(order_response(await service.get(order_id)))
    orders.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
    if cursor is not None:
        cursor_created_at, cursor_id = _decode_cursor(cursor)
        orders = [
            item for item in orders
            if (item["created_at"], item["id"]) < (cursor_created_at, cursor_id)
        ]
    page = orders[:limit]
    next_cursor = _cursor_for(page[-1]) if len(orders) > limit else None
    return {"items": page, "next_cursor": next_cursor}


@router.get("/seller/to-confirm", response_model=OrderListResponse)
async def list_orders_to_confirm(
    request: Request,
    actor: Actor = Depends(current_actor),
    service: OrderService = Depends(get_order_service),
):
    shops = await request.app.state.shop_service.list_for_owner(actor.subject)
    orders = []
    for shop in shops:
        orders.extend(
            order_response(order, seller_view=True)
            for order in await service.list_for_shop(shop.id, status=FulfillmentStatus.TO_CONFIRM)
        )
    return {"items": orders}


@seller_router.get("", response_model=OrderListResponse)
async def list_shop_orders(
    shop_id: str,
    request: Request,
    status: list[FulfillmentStatus] | None = Query(default=None, description="keep only these statuses (repeat the parameter)"),
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    actor: Actor = Depends(current_actor),
    service: OrderService = Depends(get_order_service),
):
    """The shop owner's orders, newest first, with their share on each. Same cursor as the buyer's list."""
    shop = await request.app.state.shop_service.get(shop_id)
    if actor.subject != shop.owner_id:
        raise HTTPException(status_code=403, detail="seller access required")
    wanted = set(status or [])
    orders = [
        order_response(order, seller_view=True)
        for order in await service.list_for_shop(shop_id)
        if not wanted or order.fulfillment_status in wanted
    ]
    orders.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
    if cursor is not None:
        cursor_created_at, cursor_id = _decode_cursor(cursor)
        orders = [item for item in orders if (item["created_at"], item["id"]) < (cursor_created_at, cursor_id)]
    page = orders[:limit]
    return {"items": page, "next_cursor": _cursor_for(page[-1]) if len(orders) > limit else None}


@router.get("/{order_id}", response_model=OrderResponse)
async def get_order(
    order_id: str,
    request: Request,
    actor: Actor = Depends(current_actor),
    service: OrderService = Depends(get_order_service),
):
    is_owner = await _authorize_order(request, order_id, actor)
    return order_response(await service.get(order_id), seller_view=is_owner)


@router.post("/{order_id}/transitions", response_model=OrderResponse)
async def transition_order(
    order_id: str,
    target: FulfillmentStatus,
    request: Request,
    actor: Actor = Depends(current_actor),
    service: OrderService = Depends(get_order_service),
):
    is_owner = await _authorize_order(request, order_id, actor, seller_only=True)
    return order_response(await service.transition(order_id, target, reason="api_command", actor="api"), seller_view=is_owner)


@router.post("/{order_id}/confirm", response_model=OrderResponse)
async def confirm_order(
    order_id: str,
    request: Request,
    actor: Actor = Depends(current_actor),
    service: OrderService = Depends(get_order_service),
):
    is_owner = await _authorize_order(request, order_id, actor, seller_only=True)
    order = await service.transition(order_id, FulfillmentStatus.TO_PREPARE, reason="seller_confirmed", actor="seller")
    return order_response(order, seller_view=is_owner)


@router.post("/{order_id}/ready", response_model=OrderResponse)
async def mark_order_ready(
    order_id: str,
    request: Request,
    actor: Actor = Depends(current_actor),
    service: OrderService = Depends(get_order_service),
):
    is_owner = await _authorize_order(request, order_id, actor, seller_only=True)
    await request.app.state.delivery_service.mark_ready_and_request(order_id)
    return order_response(await service.get(order_id), seller_view=is_owner)
