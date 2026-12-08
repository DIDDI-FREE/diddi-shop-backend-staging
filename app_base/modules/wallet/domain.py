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
    ORDER_REVERSED = "order_reversed"    # a refund took back (part of) what the order had earned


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

    async def list_wallets(
        self, *, negative_only: bool = False, limit: int = 50, offset: int = 0
    ) -> list[SellerWallet]:
        """Most indebted first."""
        ...

    async def total_debt(self) -> int:
        """Sum of what shops owe: the negative `available` balances, as a positive number."""
        ...
