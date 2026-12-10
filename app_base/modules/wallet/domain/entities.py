"""Seller wallet: one per shop, modelled on DiddiFood's restaurant wallet.

The balances are only the sum of the ledger lines, which are never changed. `available` may go
negative (a refund after the seller already withdrew: a debt); `pending` and `reserved` never do.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol
from uuid import uuid4


class WalletEntryType(StrEnum):
    ORDER_PENDING = "order_pending"      # earned, withdrawable after the hold delay
    ORDER_AVAILABLE = "order_available"  # earned, withdrawable at once (delay 0)
    ORDER_RELEASED = "order_released"    # the hold delay ended: earnings move from pending to available
    ORDER_REVERSED = "order_reversed"    # a refund took back (part of) what the order had earned
    REWARDS_BONUS = "rewards_bonus"      # a DIDDI bonus paid by Rewards, withdrawable at once
    WITHDRAWAL_RESERVED = "withdrawal_reserved"    # a withdrawal was asked: money set aside
    WITHDRAWAL_SUCCEEDED = "withdrawal_succeeded"  # DiddiPay paid it: the reserve is spent
    WITHDRAWAL_RELEASED = "withdrawal_released"    # DiddiPay failed it: the reserve comes back


@dataclass
class SellerWallet:
    shop_id: str
    owner_id: str
    id: str = field(default_factory=lambda: str(uuid4()))
    currency: str = "XOF"
    pending_balance: int = 0
    available_balance: int = 0
    reserved_balance: int = 0
    beneficiary: dict[str, Any] | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def apply(self, *, pending_delta: int = 0, available_delta: int = 0, reserved_delta: int = 0) -> None:
        if self.pending_balance + pending_delta < 0 or self.reserved_balance + reserved_delta < 0:
            raise ValueError("pending and reserved balances cannot become negative")
        self.pending_balance += pending_delta
        self.available_balance += available_delta
        self.reserved_balance += reserved_delta
        self.updated_at = datetime.now(UTC)


class WithdrawalStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DISPUTED = "disputed"


FINAL_WITHDRAWAL_STATUSES = {WithdrawalStatus.SUCCEEDED, WithdrawalStatus.FAILED, WithdrawalStatus.DISPUTED}


class InsufficientBalance(Exception):
    def __init__(self, available: int) -> None:
        super().__init__("insufficient available balance")
        self.available = available


@dataclass
class Withdrawal:
    shop_id: str
    owner_id: str
    requested_amount_minor: int
    provider_fee_minor: int
    payout_amount_minor: int
    beneficiary: dict[str, Any]
    requested_by: str
    idempotency_key: str
    id: str = field(default_factory=lambda: str(uuid4()))
    currency: str = "XOF"
    status: WithdrawalStatus = WithdrawalStatus.PENDING
    remote_payout_id: str | None = None
    failure_reason: str | None = None
    reconciliation_attempts: int = 0
    next_reconciliation_at: datetime | None = None
    last_reconciled_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def business_reference(self) -> str:
        return f"diddishop:shop:{self.shop_id}:withdrawal:{self.id}"


@dataclass(frozen=True)
class WithdrawalQuote:
    shop_id: str
    requested_amount_minor: int
    provider_fee_minor: int
    payout_amount_minor: int
    expires_at: datetime
    id: str = field(default_factory=lambda: str(uuid4()))
    currency: str = "XOF"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class PendingEarning:
    """Money still held in `pending` for one order."""

    shop_id: str
    order_id: str
    pending_minor: int


@dataclass(frozen=True)
class WalletEntry:
    wallet_id: str
    shop_id: str
    entry_type: WalletEntryType
    amount_minor: int
    pending_delta: int
    available_delta: int
    reserved_delta: int
    idempotency_key: str
    id: str = field(default_factory=lambda: str(uuid4()))
    order_id: str | None = None
    withdrawal_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class WalletRepository(Protocol):
    async def get_by_shop(self, shop_id: str) -> SellerWallet | None: ...

    async def apply_entry(
        self,
        shop_id: str,
        owner_id: str,
        entry_type: WalletEntryType,
        amount_minor: int,
        *,
        idempotency_key: str,
        pending_delta: int = 0,
        available_delta: int = 0,
        reserved_delta: int = 0,
        order_id: str | None = None,
        withdrawal_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WalletEntry | None:
        """Write one ledger line and move the balances in ONE transaction.

        Returns None, and changes nothing, when a line with this key already exists: replaying a
        delivery or a callback never credits twice.
        """
        ...

    async def list_entries(
        self, shop_id: str, *, limit: int = 50, offset: int = 0, order_id: str | None = None
    ) -> list[WalletEntry]: ...

    async def get_entry_by_key(self, idempotency_key: str) -> WalletEntry | None: ...

    async def set_beneficiary(self, shop_id: str, owner_id: str, beneficiary: dict[str, Any]) -> SellerWallet:
        """Create the wallet if needed and set where the money goes."""
        ...

    async def add_quote(self, quote: WithdrawalQuote) -> None: ...

    async def get_quote(self, quote_id: str) -> WithdrawalQuote | None: ...

    async def reserve_withdrawal(self, withdrawal: Withdrawal) -> tuple[Withdrawal, bool]:
        """In ONE transaction: refuse if `available` is short, store the withdrawal, write the
        `withdrawal_reserved` line and move the money from `available` to `reserved`.

        A second call with the same idempotency key returns the first withdrawal, flag False.
        Raises InsufficientBalance. Money is reserved before DiddiPay is ever called.
        """
        ...

    async def save_withdrawal(self, withdrawal: Withdrawal) -> None: ...

    async def settle_withdrawal(self, withdrawal: Withdrawal, *, succeeded: bool) -> None:
        """In ONE transaction: save the final status and spend (succeeded) or give back (failed)
        the reserve. Idempotent: a replayed callback changes nothing."""
        ...

    async def get_withdrawal(self, withdrawal_id: str) -> Withdrawal | None: ...

    async def get_withdrawal_by_key(self, idempotency_key: str) -> Withdrawal | None: ...

    async def get_withdrawal_by_remote_id(self, remote_id: str) -> Withdrawal | None: ...

    async def get_withdrawal_by_business_reference(self, reference: str) -> Withdrawal | None: ...

    async def list_withdrawals(self, shop_id: str, *, limit: int = 50, offset: int = 0) -> list[Withdrawal]: ...

    async def list_reconcilable(self, *, due_at: datetime, limit: int = 50) -> list[Withdrawal]:
        """Withdrawals not final, whose next reconciliation time has come."""
        ...

    async def list_wallets(
        self, *, negative_only: bool = False, limit: int = 50, offset: int = 0
    ) -> list[SellerWallet]:
        """Most indebted first."""
        ...

    async def list_pending_orders(self, *, limit: int = 100) -> list[PendingEarning]:
        """Orders whose ledger lines still leave money in `pending` (sum of their `pending_delta` > 0)."""
        ...

    async def total_debt(self) -> int:
        """Sum of what shops owe: the negative `available` balances, as a positive number."""
        ...
