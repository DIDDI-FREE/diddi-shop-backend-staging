import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app_base.core.wallet_models import (
    SellerWalletEntryModel,
    SellerWalletModel,
    SellerWithdrawalModel,
    SellerWithdrawalQuoteModel,
)
from app_base.modules.wallet.domain.entities import (
    FINAL_WITHDRAWAL_STATUSES,
    InsufficientBalance,
    PendingEarning,
    SellerWallet,
    WalletEntry,
    WalletEntryType,
    Withdrawal,
    WithdrawalQuote,
    WithdrawalStatus,
)


def _settlement(withdrawal: Withdrawal, succeeded: bool) -> tuple[WalletEntryType, int, int]:
    """(entry type, available delta, reserved delta) when a withdrawal ends."""
    amount = withdrawal.requested_amount_minor
    if succeeded:
        return WalletEntryType.WITHDRAWAL_SUCCEEDED, 0, -amount
    return WalletEntryType.WITHDRAWAL_RELEASED, amount, -amount


class InMemoryWalletRepository:
    def __init__(self) -> None:
        self.wallets: dict[str, SellerWallet] = {}
        self.entries: list[WalletEntry] = []
        self.withdrawals: dict[str, Withdrawal] = {}
        self.quotes: dict[str, WithdrawalQuote] = {}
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

    async def get_entry_by_key(self, idempotency_key: str) -> WalletEntry | None:
        return next((e for e in self.entries if e.idempotency_key == idempotency_key), None)

    async def list_entries(self, shop_id, *, limit=50, offset=0, order_id=None) -> list[WalletEntry]:
        rows = [e for e in reversed(self.entries) if e.shop_id == shop_id and (order_id is None or e.order_id == order_id)]
        return rows[offset: offset + limit]


    async def set_beneficiary(self, shop_id, owner_id, beneficiary) -> SellerWallet:
        async with self._lock:
            wallet = self.wallets.setdefault(shop_id, SellerWallet(shop_id, owner_id))
            wallet.beneficiary = dict(beneficiary)
            wallet.updated_at = datetime.now(UTC)
            return replace(wallet)

    async def add_quote(self, quote: WithdrawalQuote) -> None:
        self.quotes[quote.id] = quote

    async def get_quote(self, quote_id: str) -> WithdrawalQuote | None:
        return self.quotes.get(quote_id)

    async def _apply_locked(self, shop_id, owner_id, entry_type, amount, *, key, pending=0, available=0, reserved=0,
                            order_id=None, withdrawal_id=None, metadata=None) -> WalletEntry | None:
        if any(entry.idempotency_key == key for entry in self.entries):
            return None
        wallet = self.wallets.setdefault(shop_id, SellerWallet(shop_id, owner_id))
        wallet.apply(pending_delta=pending, available_delta=available, reserved_delta=reserved)
        entry = WalletEntry(wallet.id, shop_id, entry_type, amount, pending, available, reserved, key,
                            order_id=order_id, withdrawal_id=withdrawal_id, metadata=dict(metadata or {}))
        self.entries.append(entry)
        return entry

    async def reserve_withdrawal(self, withdrawal: Withdrawal) -> tuple[Withdrawal, bool]:
        async with self._lock:
            existing = next((w for w in self.withdrawals.values() if w.idempotency_key == withdrawal.idempotency_key), None)
            if existing is not None:
                return replace(existing), False
            wallet = self.wallets.get(withdrawal.shop_id)
            available = wallet.available_balance if wallet else 0
            if available < withdrawal.requested_amount_minor:
                raise InsufficientBalance(available)
            await self._apply_locked(
                withdrawal.shop_id, withdrawal.owner_id, WalletEntryType.WITHDRAWAL_RESERVED,
                withdrawal.requested_amount_minor, key=f"wallet:withdrawal:{withdrawal.id}:reserved",
                available=-withdrawal.requested_amount_minor, reserved=withdrawal.requested_amount_minor,
                withdrawal_id=withdrawal.id,
                metadata={"provider_fee_minor": withdrawal.provider_fee_minor,
                          "payout_amount_minor": withdrawal.payout_amount_minor},
            )
            self.withdrawals[withdrawal.id] = replace(withdrawal)
            return replace(withdrawal), True

    async def save_withdrawal(self, withdrawal: Withdrawal) -> None:
        self.withdrawals[withdrawal.id] = replace(withdrawal)

    async def settle_withdrawal(self, withdrawal: Withdrawal, *, succeeded: bool) -> None:
        async with self._lock:
            self.withdrawals[withdrawal.id] = replace(withdrawal)
            entry_type, available, reserved = _settlement(withdrawal, succeeded)
            await self._apply_locked(
                withdrawal.shop_id, withdrawal.owner_id, entry_type, withdrawal.requested_amount_minor,
                key=f"wallet:withdrawal:{withdrawal.id}:{entry_type.value}", available=available,
                reserved=reserved, withdrawal_id=withdrawal.id,
                metadata={"remote_payout_id": withdrawal.remote_payout_id,
                          "payout_amount_minor": withdrawal.payout_amount_minor},
            )

    async def get_withdrawal(self, withdrawal_id):
        found = self.withdrawals.get(withdrawal_id)
        return replace(found) if found else None

    def _find(self, predicate):
        found = next((w for w in self.withdrawals.values() if predicate(w)), None)
        return replace(found) if found else None

    async def get_withdrawal_by_key(self, key):
        return self._find(lambda w: w.idempotency_key == key)

    async def get_withdrawal_by_remote_id(self, remote_id):
        return self._find(lambda w: w.remote_payout_id == remote_id)

    async def get_withdrawal_by_business_reference(self, reference):
        return self._find(lambda w: w.business_reference == reference)

    async def list_withdrawals(self, shop_id, *, limit=50, offset=0) -> list[Withdrawal]:
        rows = sorted((w for w in self.withdrawals.values() if w.shop_id == shop_id),
                      key=lambda w: w.created_at, reverse=True)
        return [replace(w) for w in rows[offset: offset + limit]]

    async def list_reconcilable(self, *, due_at, limit=50) -> list[Withdrawal]:
        rows = [w for w in self.withdrawals.values()
                if w.status not in FINAL_WITHDRAWAL_STATUSES
                and w.next_reconciliation_at is not None and w.next_reconciliation_at <= due_at]
        return [replace(w) for w in sorted(rows, key=lambda w: w.next_reconciliation_at)[:limit]]

    async def list_wallets(self, *, negative_only=False, limit=50, offset=0) -> list[SellerWallet]:
        rows = sorted((w for w in self.wallets.values() if not negative_only or w.available_balance < 0),
                      key=lambda w: w.available_balance)
        return [replace(w) for w in rows[offset: offset + limit]]

    async def list_pending_orders(self, *, limit=100) -> list[PendingEarning]:
        held: dict[tuple[str, str], int] = {}
        for entry in self.entries:
            if entry.order_id is not None:
                key = (entry.shop_id, entry.order_id)
                held[key] = held.get(key, 0) + entry.pending_delta
        return [PendingEarning(shop, order, amount) for (shop, order), amount in held.items() if amount > 0][:limit]

    async def total_debt(self) -> int:
        return -sum(w.available_balance for w in self.wallets.values() if w.available_balance < 0)


def _aware(value: datetime) -> datetime:
    """SQLite returns naive datetimes: they were stored as UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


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


def _withdrawal(row: SellerWithdrawalModel) -> Withdrawal:
    return Withdrawal(
        shop_id=row.shop_id, owner_id=row.owner_id, requested_amount_minor=row.requested_amount_minor,
        provider_fee_minor=row.provider_fee_minor, payout_amount_minor=row.payout_amount_minor,
        beneficiary=json.loads(row.beneficiary), requested_by=row.requested_by,
        idempotency_key=row.idempotency_key, id=row.id, currency=row.currency,
        status=WithdrawalStatus(row.status), remote_payout_id=row.remote_payout_id,
        failure_reason=row.failure_reason, reconciliation_attempts=row.reconciliation_attempts,
        next_reconciliation_at=row.next_reconciliation_at, last_reconciled_at=row.last_reconciled_at,
        created_at=row.created_at, updated_at=row.updated_at,
    )


def _fill(row: SellerWithdrawalModel, w: Withdrawal) -> None:
    row.status = w.status.value
    row.remote_payout_id = w.remote_payout_id
    row.failure_reason = w.failure_reason
    row.reconciliation_attempts = w.reconciliation_attempts
    row.next_reconciliation_at = w.next_reconciliation_at
    row.last_reconciled_at = w.last_reconciled_at
    row.updated_at = w.updated_at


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

    async def _apply_in(
        self, session: AsyncSession, shop_id, owner_id, entry_type, amount_minor, *, idempotency_key,
        pending_delta=0, available_delta=0, reserved_delta=0, order_id=None, withdrawal_id=None,
        metadata: dict[str, Any] | None = None,
    ) -> WalletEntry | None:
        """One ledger line and its balance move inside the caller's transaction."""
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

    async def apply_entry(self, shop_id, owner_id, entry_type, amount_minor, *, idempotency_key, pending_delta=0,
                          available_delta=0, reserved_delta=0, order_id=None, withdrawal_id=None,
                          metadata: dict[str, Any] | None = None) -> WalletEntry | None:
        try:
            async with self.factory() as session, session.begin():
                return await self._apply_in(
                    session, shop_id, owner_id, entry_type, amount_minor, idempotency_key=idempotency_key,
                    pending_delta=pending_delta, available_delta=available_delta, reserved_delta=reserved_delta,
                    order_id=order_id, withdrawal_id=withdrawal_id, metadata=metadata,
                )
        except IntegrityError:
            return None  # the same key was written by a concurrent request

    async def set_beneficiary(self, shop_id, owner_id, beneficiary) -> SellerWallet:
        async with self.factory() as session, session.begin():
            row = await self._locked_wallet(session, shop_id, owner_id)
            row.beneficiary = json.dumps(beneficiary, separators=(",", ":"))
            row.updated_at = datetime.now(UTC)
            return _wallet(row)

    async def add_quote(self, quote: WithdrawalQuote) -> None:
        async with self.factory() as session, session.begin():
            session.add(SellerWithdrawalQuoteModel(
                id=quote.id, shop_id=quote.shop_id, requested_amount_minor=quote.requested_amount_minor,
                provider_fee_minor=quote.provider_fee_minor, payout_amount_minor=quote.payout_amount_minor,
                currency=quote.currency, created_at=quote.created_at, expires_at=quote.expires_at,
            ))

    async def get_quote(self, quote_id: str) -> WithdrawalQuote | None:
        async with self.factory() as session:
            row = await session.get(SellerWithdrawalQuoteModel, quote_id)
            if row is None:
                return None
            return WithdrawalQuote(
                row.shop_id, row.requested_amount_minor, row.provider_fee_minor, row.payout_amount_minor,
                _aware(row.expires_at), id=row.id, currency=row.currency, created_at=_aware(row.created_at),
            )

    async def reserve_withdrawal(self, withdrawal: Withdrawal) -> tuple[Withdrawal, bool]:
        try:
            async with self.factory() as session, session.begin():
                locked = await self._locked_wallet(session, withdrawal.shop_id, withdrawal.owner_id)
                existing = (await session.execute(
                    select(SellerWithdrawalModel).where(SellerWithdrawalModel.idempotency_key == withdrawal.idempotency_key)
                )).scalar_one_or_none()
                if existing is not None:
                    return _withdrawal(existing), False
                if locked.available_balance < withdrawal.requested_amount_minor:
                    raise InsufficientBalance(locked.available_balance)
                session.add(SellerWithdrawalModel(
                    id=withdrawal.id, shop_id=withdrawal.shop_id, owner_id=withdrawal.owner_id,
                    requested_amount_minor=withdrawal.requested_amount_minor,
                    provider_fee_minor=withdrawal.provider_fee_minor,
                    payout_amount_minor=withdrawal.payout_amount_minor, currency=withdrawal.currency,
                    beneficiary=json.dumps(withdrawal.beneficiary, separators=(",", ":")),
                    requested_by=withdrawal.requested_by, idempotency_key=withdrawal.idempotency_key,
                    status=withdrawal.status.value, created_at=withdrawal.created_at,
                    updated_at=withdrawal.updated_at,
                    reconciliation_attempts=0,
                ))
                await self._apply_in(
                    session, withdrawal.shop_id, withdrawal.owner_id, WalletEntryType.WITHDRAWAL_RESERVED,
                    withdrawal.requested_amount_minor, idempotency_key=f"wallet:withdrawal:{withdrawal.id}:reserved",
                    available_delta=-withdrawal.requested_amount_minor, reserved_delta=withdrawal.requested_amount_minor,
                    withdrawal_id=withdrawal.id,
                    metadata={"provider_fee_minor": withdrawal.provider_fee_minor,
                              "payout_amount_minor": withdrawal.payout_amount_minor},
                )
                return withdrawal, True
        except IntegrityError:
            # Same idempotency key written by a concurrent request: it is the one that counts.
            existing = await self.get_withdrawal_by_key(withdrawal.idempotency_key)
            if existing is None:
                raise
            return existing, False

    async def save_withdrawal(self, withdrawal: Withdrawal) -> None:
        async with self.factory() as session, session.begin():
            row = await session.get(SellerWithdrawalModel, withdrawal.id)
            if row is not None:
                _fill(row, withdrawal)

    async def settle_withdrawal(self, withdrawal: Withdrawal, *, succeeded: bool) -> None:
        entry_type, available, reserved = _settlement(withdrawal, succeeded)
        try:
            async with self.factory() as session, session.begin():
                row = await session.get(SellerWithdrawalModel, withdrawal.id)
                if row is not None:
                    _fill(row, withdrawal)
                await self._apply_in(
                    session, withdrawal.shop_id, withdrawal.owner_id, entry_type, withdrawal.requested_amount_minor,
                    idempotency_key=f"wallet:withdrawal:{withdrawal.id}:{entry_type.value}",
                    available_delta=available, reserved_delta=reserved, withdrawal_id=withdrawal.id,
                    metadata={"remote_payout_id": withdrawal.remote_payout_id,
                              "payout_amount_minor": withdrawal.payout_amount_minor},
                )
        except IntegrityError:
            return  # the same settlement was written by a concurrent request

    async def _one(self, *conditions) -> Withdrawal | None:
        async with self.factory() as session:
            row = (await session.execute(select(SellerWithdrawalModel).where(*conditions))).scalars().first()
            return _withdrawal(row) if row else None

    async def get_withdrawal(self, withdrawal_id):
        return await self._one(SellerWithdrawalModel.id == withdrawal_id)

    async def get_withdrawal_by_key(self, key):
        return await self._one(SellerWithdrawalModel.idempotency_key == key)

    async def get_withdrawal_by_remote_id(self, remote_id):
        return await self._one(SellerWithdrawalModel.remote_payout_id == remote_id)

    async def get_withdrawal_by_business_reference(self, reference):
        # `diddishop:shop:{shop_id}:withdrawal:{id}`: the id is the last segment.
        withdrawal_id = reference.rsplit(":", 1)[-1]
        found = await self._one(SellerWithdrawalModel.id == withdrawal_id)
        return found if found is not None and found.business_reference == reference else None

    async def list_withdrawals(self, shop_id, *, limit=50, offset=0) -> list[Withdrawal]:
        query = (select(SellerWithdrawalModel).where(SellerWithdrawalModel.shop_id == shop_id)
                 .order_by(SellerWithdrawalModel.created_at.desc()).limit(limit).offset(offset))
        async with self.factory() as session:
            return [_withdrawal(row) for row in (await session.execute(query)).scalars()]

    async def list_reconcilable(self, *, due_at, limit=50) -> list[Withdrawal]:
        final = [status.value for status in FINAL_WITHDRAWAL_STATUSES]
        query = (select(SellerWithdrawalModel)
                 .where(SellerWithdrawalModel.status.not_in(final),
                        SellerWithdrawalModel.next_reconciliation_at.is_not(None),
                        SellerWithdrawalModel.next_reconciliation_at <= due_at)
                 .order_by(SellerWithdrawalModel.next_reconciliation_at).limit(limit))
        async with self.factory() as session:
            return [_withdrawal(row) for row in (await session.execute(query)).scalars()]

    async def list_wallets(self, *, negative_only=False, limit=50, offset=0) -> list[SellerWallet]:
        query = select(SellerWalletModel)
        if negative_only:
            query = query.where(SellerWalletModel.available_balance < 0)
        query = query.order_by(SellerWalletModel.available_balance.asc(), SellerWalletModel.shop_id).limit(limit).offset(offset)
        async with self.factory() as session:
            return [_wallet(row) for row in (await session.execute(query)).scalars()]

    async def list_pending_orders(self, *, limit=100) -> list[PendingEarning]:
        pending = func.sum(SellerWalletEntryModel.pending_delta)
        query = (
            select(SellerWalletEntryModel.shop_id, SellerWalletEntryModel.order_id, pending)
            .where(SellerWalletEntryModel.order_id.is_not(None))
            .group_by(SellerWalletEntryModel.shop_id, SellerWalletEntryModel.order_id)
            .having(pending > 0)
            .order_by(func.min(SellerWalletEntryModel.seq))
            .limit(limit)
        )
        async with self.factory() as session:
            return [PendingEarning(shop, order, int(amount)) for shop, order, amount in (await session.execute(query)).all()]

    async def total_debt(self) -> int:
        async with self.factory() as session:
            total = (await session.execute(
                select(func.coalesce(func.sum(-SellerWalletModel.available_balance), 0))
                .where(SellerWalletModel.available_balance < 0)
            )).scalar_one()
            return int(total)

    async def get_entry_by_key(self, idempotency_key: str) -> WalletEntry | None:
        async with self.factory() as session:
            row = (await session.execute(
                select(SellerWalletEntryModel).where(SellerWalletEntryModel.idempotency_key == idempotency_key)
            )).scalars().first()
            return _entry(row) if row else None

    async def list_entries(self, shop_id, *, limit=50, offset=0, order_id=None) -> list[WalletEntry]:
        query = select(SellerWalletEntryModel).where(SellerWalletEntryModel.shop_id == shop_id)
        if order_id is not None:
            query = query.where(SellerWalletEntryModel.order_id == order_id)
        query = query.order_by(SellerWalletEntryModel.seq.desc()).limit(limit).offset(offset)
        async with self.factory() as session:
            return [_entry(row) for row in (await session.execute(query)).scalars()]
