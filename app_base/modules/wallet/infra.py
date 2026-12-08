import asyncio
import json
from dataclasses import replace
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app_base.core.wallet_models import SellerWalletEntryModel, SellerWalletModel
from app_base.modules.wallet.domain import SellerWallet, WalletEntry, WalletEntryType


class InMemoryWalletRepository:
    def __init__(self) -> None:
        self.wallets: dict[str, SellerWallet] = {}
        self.entries: list[WalletEntry] = []
        self._lock = asyncio.Lock()

    async def get_by_shop(self, shop_id: str) -> SellerWallet | None:
        wallet = self.wallets.get(shop_id)
        return replace(wallet) if wallet else None

    async def apply_entry(
        self, shop_id, owner_id, entry_type, amount_minor, *, idempotency_key, pending_delta=0,
        available_delta=0, reserved_delta=0, order_id=None, withdrawal_id=None, metadata=None,
    ) -> WalletEntry | None:
        async with self._lock:
            if any(entry.idempotency_key == idempotency_key for entry in self.entries):
                return None
            wallet = self.wallets.setdefault(shop_id, SellerWallet(shop_id, owner_id))
            wallet.apply(pending_delta=pending_delta, available_delta=available_delta, reserved_delta=reserved_delta)
            entry = WalletEntry(
                wallet.id, shop_id, WalletEntryType(entry_type), amount_minor, pending_delta, available_delta,
                reserved_delta, idempotency_key, order_id=order_id, withdrawal_id=withdrawal_id,
                metadata=dict(metadata or {}),
            )
            self.entries.append(entry)
            return entry

    async def list_entries(self, shop_id, *, limit=50, offset=0, order_id=None) -> list[WalletEntry]:
        rows = [e for e in reversed(self.entries) if e.shop_id == shop_id and (order_id is None or e.order_id == order_id)]
        return rows[offset: offset + limit]


    async def list_wallets(self, *, negative_only=False, limit=50, offset=0) -> list[SellerWallet]:
        rows = sorted((w for w in self.wallets.values() if not negative_only or w.available_balance < 0),
                      key=lambda w: w.available_balance)
        return [replace(w) for w in rows[offset: offset + limit]]

    async def total_debt(self) -> int:
        return -sum(w.available_balance for w in self.wallets.values() if w.available_balance < 0)


def _wallet(row: SellerWalletModel) -> SellerWallet:
    return SellerWallet(
        shop_id=row.shop_id, owner_id=row.owner_id, id=row.id, currency=row.currency,
        pending_balance=row.pending_balance, available_balance=row.available_balance,
        reserved_balance=row.reserved_balance,
        beneficiary=json.loads(row.beneficiary) if row.beneficiary else None,
        created_at=row.created_at, updated_at=row.updated_at,
    )


def _entry(row: SellerWalletEntryModel) -> WalletEntry:
    return WalletEntry(
        wallet_id=row.wallet_id, shop_id=row.shop_id, entry_type=WalletEntryType(row.entry_type),
        amount_minor=row.amount_minor, pending_delta=row.pending_delta, available_delta=row.available_delta,
        reserved_delta=row.reserved_delta, idempotency_key=row.idempotency_key, id=row.id,
        order_id=row.order_id, withdrawal_id=row.withdrawal_id,
        metadata=json.loads(row.entry_metadata or "{}"), created_at=row.created_at,
    )


class SqlWalletRepository:
    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self.factory = factory

    async def get_by_shop(self, shop_id: str) -> SellerWallet | None:
        async with self.factory() as session:
            row = (await session.execute(
                select(SellerWalletModel).where(SellerWalletModel.shop_id == shop_id)
            )).scalar_one_or_none()
            return _wallet(row) if row else None

    async def _locked_wallet(self, session: AsyncSession, shop_id: str, owner_id: str) -> SellerWalletModel:
        query = select(SellerWalletModel).where(SellerWalletModel.shop_id == shop_id).with_for_update()
        row = (await session.execute(query)).scalar_one_or_none()
        if row is not None:
            return row
        wallet = SellerWallet(shop_id, owner_id)
        try:
            async with session.begin_nested():
                session.add(SellerWalletModel(
                    id=wallet.id, shop_id=shop_id, owner_id=owner_id, currency=wallet.currency,
                    pending_balance=0, available_balance=0, reserved_balance=0,
                    created_at=wallet.created_at, updated_at=wallet.updated_at,
                ))
        except IntegrityError:  # another request created it first: take its lock
            pass
        return (await session.execute(query)).scalar_one()

    async def apply_entry(
        self, shop_id, owner_id, entry_type, amount_minor, *, idempotency_key, pending_delta=0,
        available_delta=0, reserved_delta=0, order_id=None, withdrawal_id=None, metadata: dict[str, Any] | None = None,
    ) -> WalletEntry | None:
        try:
            async with self.factory() as session, session.begin():
                row = await self._locked_wallet(session, shop_id, owner_id)
                existing = (await session.execute(
                    select(SellerWalletEntryModel.seq).where(SellerWalletEntryModel.idempotency_key == idempotency_key)
                )).scalar_one_or_none()
                if existing is not None:
                    return None
                wallet = _wallet(row)
                wallet.apply(pending_delta=pending_delta, available_delta=available_delta, reserved_delta=reserved_delta)
                row.pending_balance = wallet.pending_balance
                row.available_balance = wallet.available_balance
                row.reserved_balance = wallet.reserved_balance
                row.updated_at = wallet.updated_at
                entry = WalletEntry(
                    row.id, shop_id, WalletEntryType(entry_type), amount_minor, pending_delta, available_delta,
                    reserved_delta, idempotency_key, order_id=order_id, withdrawal_id=withdrawal_id,
                    metadata=dict(metadata or {}),
                )
                session.add(SellerWalletEntryModel(
                    id=entry.id, wallet_id=entry.wallet_id, shop_id=shop_id, entry_type=entry.entry_type.value,
                    amount_minor=amount_minor, pending_delta=pending_delta, available_delta=available_delta,
                    reserved_delta=reserved_delta, order_id=order_id, withdrawal_id=withdrawal_id,
                    idempotency_key=idempotency_key,
                    entry_metadata=json.dumps(entry.metadata, separators=(",", ":"), default=str),
                    created_at=entry.created_at,
                ))
                return entry
        except IntegrityError:
            return None  # the same key was written by a concurrent request

    async def list_wallets(self, *, negative_only=False, limit=50, offset=0) -> list[SellerWallet]:
        query = select(SellerWalletModel)
        if negative_only:
            query = query.where(SellerWalletModel.available_balance < 0)
        query = query.order_by(SellerWalletModel.available_balance.asc(), SellerWalletModel.shop_id).limit(limit).offset(offset)
        async with self.factory() as session:
            return [_wallet(row) for row in (await session.execute(query)).scalars()]

    async def total_debt(self) -> int:
        async with self.factory() as session:
            total = (await session.execute(
                select(func.coalesce(func.sum(-SellerWalletModel.available_balance), 0))
                .where(SellerWalletModel.available_balance < 0)
            )).scalar_one()
            return int(total)

    async def list_entries(self, shop_id, *, limit=50, offset=0, order_id=None) -> list[WalletEntry]:
        query = select(SellerWalletEntryModel).where(SellerWalletEntryModel.shop_id == shop_id)
        if order_id is not None:
            query = query.where(SellerWalletEntryModel.order_id == order_id)
        query = query.order_by(SellerWalletEntryModel.seq.desc()).limit(limit).offset(offset)
        async with self.factory() as session:
            return [_entry(row) for row in (await session.execute(query)).scalars()]
