"""Seller wallet W4 on SQL: the reserve is atomic, a withdrawal is settled once."""
import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.platform_models import Base
from app_base.modules.wallet.domain.entities import (
    InsufficientBalance,
    WalletEntryType,
    Withdrawal,
    WithdrawalQuote,
    WithdrawalStatus,
)
from app_base.modules.wallet.infra.repositories import SqlWalletRepository

POSTGRES_URL = os.getenv("DIDDI_SHOP_TEST_POSTGRES_URL", "")


def _withdrawal(key="k1", amount=5_000, shop="shop"):
    return Withdrawal(shop, "owner", amount, 100, amount - 100, {"type": "mobile_money", "network": "orange", "phone": "+2250700000000"},
                      "owner", key)


async def _fund(repository, amount=10_000, shop="shop"):
    await repository.apply_entry(shop, "owner", WalletEntryType.ORDER_AVAILABLE, amount,
                                 idempotency_key=f"fund-{shop}", available_delta=amount)


async def _balances(repository, shop="shop"):
    wallet = await repository.get_by_shop(shop)
    return wallet.pending_balance, wallet.available_balance, wallet.reserved_balance


@pytest_asyncio.fixture
async def repository():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield SqlWalletRepository(async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


@pytest.mark.asyncio
async def test_reserve_moves_the_money_and_replays_by_key(repository):
    await _fund(repository)
    first, created = await repository.reserve_withdrawal(_withdrawal())
    again, created_again = await repository.reserve_withdrawal(_withdrawal())
    assert created and not created_again and again.id == first.id
    assert await _balances(repository) == (0, 5_000, 5_000)
    assert (await repository.get_withdrawal_by_key("k1")).beneficiary["network"] == "orange"
    assert (await repository.get_withdrawal_by_business_reference(first.business_reference)).id == first.id
    assert await repository.get_withdrawal_by_business_reference("diddishop:shop:shop:withdrawal:other") is None


@pytest.mark.asyncio
async def test_reserve_refuses_what_is_not_available_and_writes_nothing(repository):
    await _fund(repository, 3_000)
    with pytest.raises(InsufficientBalance) as short:
        await repository.reserve_withdrawal(_withdrawal())
    assert short.value.available == 3_000
    assert await repository.get_withdrawal_by_key("k1") is None
    assert await _balances(repository) == (0, 3_000, 0)


@pytest.mark.asyncio
async def test_settlement_is_atomic_and_idempotent(repository):
    await _fund(repository)
    withdrawal, _ = await repository.reserve_withdrawal(_withdrawal())
    withdrawal.status, withdrawal.remote_payout_id = WithdrawalStatus.SUCCEEDED, "po-1"
    await repository.settle_withdrawal(withdrawal, succeeded=True)
    await repository.settle_withdrawal(withdrawal, succeeded=True)
    assert await _balances(repository) == (0, 5_000, 0)
    stored = await repository.get_withdrawal(withdrawal.id)
    assert stored.status == WithdrawalStatus.SUCCEEDED and stored.remote_payout_id == "po-1"
    assert (await repository.get_withdrawal_by_remote_id("po-1")).id == withdrawal.id
    types = sorted(e.entry_type.value for e in await repository.list_entries("shop"))
    assert types == ["order_available", "withdrawal_reserved", "withdrawal_succeeded"]


@pytest.mark.asyncio
async def test_a_failed_withdrawal_returns_to_available(repository):
    await _fund(repository)
    withdrawal, _ = await repository.reserve_withdrawal(_withdrawal())
    withdrawal.status = WithdrawalStatus.FAILED
    await repository.settle_withdrawal(withdrawal, succeeded=False)
    assert await _balances(repository) == (0, 10_000, 0)


@pytest.mark.asyncio
async def test_beneficiary_quotes_and_reconcilable_listing(repository):
    wallet = await repository.set_beneficiary("shop", "owner", {"type": "mobile_money", "network": "wave", "phone": "+2250700000000"})
    assert wallet.beneficiary["network"] == "wave" and wallet.available_balance == 0
    quote = WithdrawalQuote("shop", 10_000, 100, 9_900, datetime.now(UTC) + timedelta(minutes=15))
    await repository.add_quote(quote)
    loaded = await repository.get_quote(quote.id)
    assert (loaded.payout_amount_minor, loaded.shop_id) == (9_900, "shop") and loaded.expires_at > datetime.now(UTC)

    await _fund(repository)
    due, _ = await repository.reserve_withdrawal(_withdrawal("due", 2_000))
    later, _ = await repository.reserve_withdrawal(_withdrawal("later", 2_000))
    done, _ = await repository.reserve_withdrawal(_withdrawal("done", 2_000))
    now = datetime.now(UTC)
    due.status, due.next_reconciliation_at = WithdrawalStatus.PROCESSING, now - timedelta(seconds=5)
    later.status, later.next_reconciliation_at = WithdrawalStatus.PROCESSING, now + timedelta(minutes=5)
    done.status, done.next_reconciliation_at = WithdrawalStatus.SUCCEEDED, now - timedelta(seconds=5)
    for item in (due, later, done):
        await repository.save_withdrawal(item)
    assert [w.id for w in await repository.list_reconcilable(due_at=now)] == [due.id]
    assert len(await repository.list_withdrawals("shop")) == 3


@pytest.mark.asyncio
@pytest.mark.skipif(not POSTGRES_URL, reason="needs a disposable PostgreSQL (DIDDI_SHOP_TEST_POSTGRES_URL)")
async def test_postgres_concurrent_withdrawals_never_reserve_more_than_available():
    assert "shop_test" in POSTGRES_URL, "refusing to run against a database that is not the disposable test one"
    engine = create_async_engine(POSTGRES_URL)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    repository = SqlWalletRepository(async_sessionmaker(engine, expire_on_commit=False))
    await _fund(repository, 10_000)
    results = await asyncio.gather(
        *[repository.reserve_withdrawal(_withdrawal(f"k{i}", 5_000)) for i in range(6)], return_exceptions=True
    )
    won = [r for r in results if isinstance(r, tuple) and r[1]]
    refused = [r for r in results if isinstance(r, InsufficientBalance)]
    assert len(won) == 2 and len(refused) == 4
    assert await _balances(repository) == (0, 0, 10_000)
    # the same key sent six times at once reserves once
    await _fund(repository, 10_000, shop="other")
    same = await asyncio.gather(*[repository.reserve_withdrawal(_withdrawal("same", 5_000, "other")) for _ in range(6)])
    assert sum(created for _w, created in same) == 1
    assert len({w.id for w, _c in same}) == 1
    assert await _balances(repository, "other") == (0, 5_000, 5_000)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
    await engine.dispose()
