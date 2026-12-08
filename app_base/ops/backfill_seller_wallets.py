"""Operator command: credit the seller wallets for orders delivered before they existed.

    python -m app_base.ops.backfill_seller_wallets            # dry run: counts, writes nothing
    python -m app_base.ops.backfill_seller_wallets --apply    # credits, idempotent

Read the dry-run report first: `total_credited_minor` is the money the sellers will be owed.
"""

import argparse
import asyncio
import json
from dataclasses import asdict

from app_base.core.business_repositories import SqlOrderRepository, SqlShopRepository
from app_base.core.database import build_engine, build_session_factory
from app_base.core.settings import get_settings
from app_base.modules.wallet.application import SellerWalletService
from app_base.modules.wallet.backfill import WalletBackfillService
from app_base.modules.wallet.infra import SqlWalletRepository


async def main(apply: bool) -> dict:
    settings = get_settings()
    engine = build_engine(settings.database_url)
    try:
        factory = build_session_factory(engine)
        wallet = SellerWalletService(
            SqlWalletRepository(factory), SqlShopRepository(factory), funds_hold_hours=settings.seller_funds_hold_hours
        )
        service = WalletBackfillService(
            SqlOrderRepository(factory), wallet, commission_bps=settings.seller_commission_bps
        )
        return asdict(await service.run(dry_run=not apply))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the credits (default: dry run)")
    print(json.dumps(asyncio.run(main(parser.parse_args().apply)), indent=2))
