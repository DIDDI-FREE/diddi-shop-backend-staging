from datetime import datetime

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app_base.core.auth_deps import Actor, current_actor
from app_base.modules.admin.presentation.router import admin_actor
from app_base.modules.wallet.application.use_cases import SellerWalletService
from app_base.modules.wallet.application.withdrawals import WithdrawalService, mask_phone
from app_base.modules.wallet.domain.entities import (
    SellerWallet,
    WalletEntry,
    Withdrawal,
    WithdrawalQuote,
)
from app_base.shared_kernel.money import XofAmount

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
    beneficiary: dict | None = None  # network and masked phone only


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
        beneficiary=(
            {"network": wallet.beneficiary["network"], "phone_masked": mask_phone(wallet.beneficiary["phone"])}
            if wallet.beneficiary else None
        ),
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


def withdrawal_service(request: Request) -> WithdrawalService:
    return request.app.state.withdrawal_service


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


class BeneficiaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    network: str = Field(min_length=1, max_length=32)
    phone: str = Field(min_length=1, max_length=32)


class QuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_minor: XofAmount = Field(gt=0)


class WithdrawalRequest(QuoteRequest):
    quote_id: str | None = None


class QuoteResponse(BaseModel):
    quote_id: str
    requested_minor: int
    fee_minor: int
    payout_minor: int
    currency: str
    expires_at: datetime


class WithdrawalResponse(BaseModel):
    id: str
    status: str
    requested_minor: int
    fee_minor: int
    payout_minor: int
    currency: str
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime


class WithdrawalListResponse(BaseModel):
    items: list[WithdrawalResponse]


def quote_response(quote: WithdrawalQuote) -> QuoteResponse:
    return QuoteResponse(
        quote_id=quote.id, requested_minor=quote.requested_amount_minor, fee_minor=quote.provider_fee_minor,
        payout_minor=quote.payout_amount_minor, currency=quote.currency, expires_at=quote.expires_at,
    )


def withdrawal_response(w: Withdrawal) -> WithdrawalResponse:
    return WithdrawalResponse(
        id=w.id, status=w.status.value, requested_minor=w.requested_amount_minor, fee_minor=w.provider_fee_minor,
        payout_minor=w.payout_amount_minor, currency=w.currency, failure_reason=w.failure_reason,
        created_at=w.created_at, updated_at=w.updated_at,
    )


@router.put("/beneficiary", response_model=WalletResponse)
async def configure_beneficiary(
    shop_id: str, body: BeneficiaryRequest, actor: Actor = Depends(current_actor),
    service: WithdrawalService = Depends(withdrawal_service),
):
    return wallet_response(await service.configure_beneficiary(shop_id, actor.subject, body.network, body.phone))


@router.post("/withdrawal-quotes", response_model=QuoteResponse)
async def create_quote(
    shop_id: str, body: QuoteRequest, actor: Actor = Depends(current_actor),
    service: WithdrawalService = Depends(withdrawal_service),
):
    return quote_response(await service.create_quote(shop_id, actor.subject, body.amount_minor))


@router.post("/withdrawals", response_model=WithdrawalResponse)
async def request_withdrawal(
    shop_id: str, body: WithdrawalRequest, actor: Actor = Depends(current_actor),
    service: WithdrawalService = Depends(withdrawal_service),
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=128),
):
    return withdrawal_response(await service.request_withdrawal(
        shop_id, actor.subject, body.amount_minor, f"diddishop:withdrawal:{shop_id}:{idempotency_key}", body.quote_id
    ))


@router.get("/withdrawals", response_model=WithdrawalListResponse)
async def list_withdrawals(
    shop_id: str, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
    actor: Actor = Depends(current_actor), service: WithdrawalService = Depends(withdrawal_service),
):
    return {"items": [withdrawal_response(w) for w in await service.list_withdrawals(shop_id, actor.subject, limit=limit, offset=offset)]}


@router.get("/withdrawals/{withdrawal_id}", response_model=WithdrawalResponse)
async def get_withdrawal(
    shop_id: str, withdrawal_id: str, actor: Actor = Depends(current_actor),
    service: WithdrawalService = Depends(withdrawal_service),
):
    return withdrawal_response(await service.get_withdrawal(shop_id, actor.subject, withdrawal_id))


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
