from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app_base.core.auth_deps import Actor, current_actor
from app_base.modules.admin.presentation.router import admin_actor
from app_base.modules.wallet.application import SellerWalletService
from app_base.modules.wallet.domain import SellerWallet, WalletEntry

router = APIRouter(prefix="/v1/seller/shops/{shop_id}/wallet", tags=["seller-wallet"])
admin_router = APIRouter(prefix="/v1/admin/shop/seller-wallets", tags=["admin-shop"])


class WalletResponse(BaseModel):
    shop_id: str
    currency: str
    pending_minor: int
    available_minor: int
    reserved_minor: int
    debt_minor: int  # what the shop owes when `available_minor` is negative, else 0
    beneficiary_configured: bool


class WalletEntryResponse(BaseModel):
    id: str
    type: str
    amount_minor: int
    pending_delta_minor: int
    available_delta_minor: int
    reserved_delta_minor: int
    order_id: str | None
    details: dict
    created_at: datetime


class WalletEntryListResponse(BaseModel):
    items: list[WalletEntryResponse]


def wallet_response(wallet: SellerWallet) -> WalletResponse:
    return WalletResponse(
        shop_id=wallet.shop_id, currency=wallet.currency, pending_minor=wallet.pending_balance,
        available_minor=wallet.available_balance, reserved_minor=wallet.reserved_balance,
        debt_minor=max(0, -wallet.available_balance), beneficiary_configured=wallet.beneficiary is not None,
    )


def entry_response(entry: WalletEntry) -> WalletEntryResponse:
    return WalletEntryResponse(
        id=entry.id, type=entry.entry_type.value, amount_minor=entry.amount_minor,
        pending_delta_minor=entry.pending_delta, available_delta_minor=entry.available_delta,
        reserved_delta_minor=entry.reserved_delta, order_id=entry.order_id,
        details=entry.metadata, created_at=entry.created_at,
    )


def wallet_service(request: Request) -> SellerWalletService:
    return request.app.state.wallet_service


@router.get("", response_model=WalletResponse)
async def get_wallet(shop_id: str, actor: Actor = Depends(current_actor), service: SellerWalletService = Depends(wallet_service)):
    return wallet_response(await service.get_wallet(shop_id, actor.subject))


@router.get("/entries", response_model=WalletEntryListResponse)
async def list_entries(
    shop_id: str,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    order_id: str | None = None,
    actor: Actor = Depends(current_actor),
    service: SellerWalletService = Depends(wallet_service),
):
    entries = await service.list_entries(shop_id, actor.subject, limit=limit, offset=offset, order_id=order_id)
    return {"items": [entry_response(entry) for entry in entries]}


class AdminWalletResponse(WalletResponse):
    owner_id: str
    updated_at: datetime


class AdminWalletListResponse(BaseModel):
    items: list[AdminWalletResponse]
    total_debt_minor: int  # all shops, not only this page


@admin_router.get("", response_model=AdminWalletListResponse)
async def list_seller_wallets(
    negative: bool = False,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _actor: Actor = Depends(admin_actor),
    service: SellerWalletService = Depends(wallet_service),
):
    wallets = await service.list_wallets(negative_only=negative, limit=limit, offset=offset)
    return {
        "items": [{**wallet_response(w).model_dump(), "owner_id": w.owner_id, "updated_at": w.updated_at} for w in wallets],
        "total_debt_minor": await service.total_debt(),
    }
