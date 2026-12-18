import asyncio
import contextlib
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

from app_base.core.auth_deps import JwtVerifier
from app_base.core.business_repositories import (
    SqlCartRepository,
    SqlCheckoutRepository,
    SqlClaimRepository,
    SqlDeliveryRepository,
    SqlOrderRepository,
    SqlProductRepository,
    SqlShopRepository,
)
from app_base.core.database import build_engine, build_session_factory
from app_base.core.durable_stores import SqlIdempotencyStore, SqlInboxStore, SqlOutboxStore
from app_base.core.idempotency import InMemoryIdempotencyStore
from app_base.core.rate_limit import SlidingWindowLimiter
from app_base.modules.analytics.application.collector import EventCollector
from app_base.modules.analytics.application.retention import UsageRetentionService
from app_base.modules.analytics.application.server_events import OrderEventRecorder
from app_base.modules.analytics.infra.repositories import InMemoryUsageEventRepository, SqlUsageEventRepository
from app_base.core.console_logging import configure_console_logging
from app_base.core.integration_registry import build_integrations
from app_base.core.settings import get_settings
from app_base.core.telemetry import configure_telemetry
from app_base.integrations.checkout_ports import (
    DiddiPayPaymentIntentPort,
    DiddiSendDeliveryQuotePort,
)
from app_base.integrations.payout_gateway import DiddiPayPayoutGateway
from app_base.modules.admin.application.use_cases import AdminService
from app_base.modules.audit.application.use_cases import AuditService
from app_base.modules.cart.application.use_cases import CartService
from app_base.modules.cart.infra.repositories import InMemoryCartRepository
from app_base.modules.catalog.application.documents import DigitalDocumentService
from app_base.modules.catalog.application.use_cases import CatalogService
from app_base.modules.catalog.infra.pdf_inspector import PdfiumInspector
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.checkout.application.checkout_service import CheckoutApplicationService
from app_base.modules.checkout.application.expiry import UnpaidOrderExpiryService
from app_base.modules.checkout.infra.repositories import InMemoryCheckoutRepository
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.comms.application.use_cases import CommunicationService
from app_base.modules.delivery.application.use_cases import DeliveryService
from app_base.modules.delivery.infra.repositories import InMemoryDeliveryRepository
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.orders.application.services import OrderService
from app_base.modules.library.application.fulfilment import DigitalFulfilment
from app_base.modules.library.application.reader import PageRateLimiter, ReaderService
from app_base.modules.library.infra.document_store import DiskDocumentStore
from app_base.modules.library.infra.page_renderer import PdfiumPageRenderer
from app_base.modules.library.infra.repositories import InMemoryEntitlementRepository, SqlEntitlementRepository
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository
from app_base.modules.rewards.application.facts import RewardFactReporter, RewardFactSender
from app_base.modules.rewards.application.use_cases import RewardsService
from app_base.modules.rewards.infra.facts_store import InMemoryRewardFactStore, SqlRewardFactStore
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository
from app_base.modules.support.application.use_cases import SupportContextService
from app_base.modules.wallet.application.rewards_bonus import RewardsBonusService
from app_base.modules.wallet.application.use_cases import SellerWalletService
from app_base.modules.wallet.application.withdrawals import WithdrawalService
from app_base.modules.wallet.infra.repositories import InMemoryWalletRepository, SqlWalletRepository
from app_base.shared_kernel.events.outbox import OutboxMessage
from app_base.workers.in_memory_inbox import InMemoryProcessedEvents
from app_base.workers.periodic import run_periodically
from app_base.workers.refund_reconciliation import run_refund_reconciliation


def _housekeeping_tasks(app: FastAPI, settings) -> list[asyncio.Task]:
    jobs = [
        ("purge-usage-events", app.state.usage_retention.run_once, settings.events_maintenance_interval_seconds),
        ("release-seller-funds", app.state.wallet_service.release_due_funds,
         settings.wallet_funds_release_interval_seconds),
    ]
    return [asyncio.create_task(run_periodically(name, job, interval)) for name, job, interval in jobs if interval > 0]


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.settings = get_settings()
    app.state.settings.validate_external_configuration()
    app.state.telemetry = configure_telemetry(app.state.settings)
    app.state.jwt_verifier = JwtVerifier(
        jwks_url=app.state.settings.diddifreeid_jwks_url,
        audience=app.state.settings.jwt_audience,
        issuer=app.state.settings.diddifreeid_issuer,
    )
    configure_console_logging()
    app.state.integrations = build_integrations(app.state.settings)
    app.state.db_engine = build_engine(app.state.settings.database_url)
    app.state.db_session_factory = build_session_factory(app.state.db_engine)
    app.state.redis = Redis.from_url(app.state.settings.redis_url, decode_responses=False)
    if app.state.settings.environment == "development":
        app.state.outbox: list[OutboxMessage] = []
        app.state.processed_events = InMemoryProcessedEvents()
        app.state.idempotency_store = InMemoryIdempotencyStore()
        app.state.idempotency_store_factory = lambda _scope: app.state.idempotency_store
    else:
        app.state.outbox = SqlOutboxStore(app.state.db_session_factory)
        app.state.processed_events = SqlInboxStore(app.state.db_session_factory)
        app.state.idempotency_store_factory = lambda scope: SqlIdempotencyStore(app.state.db_session_factory, scope)
    if app.state.settings.environment == "development":
        app.state.order_repository = InMemoryOrderRepository()
        app.state.shop_repository = InMemoryShopRepository()
        app.state.product_repository = InMemoryProductRepository()
        app.state.cart_repository = InMemoryCartRepository()
        app.state.checkout_repository = InMemoryCheckoutRepository()
        app.state.claim_repository = InMemoryClaimRepository()
        app.state.delivery_repository = InMemoryDeliveryRepository()
    else:
        app.state.order_repository = SqlOrderRepository(app.state.db_session_factory)
        app.state.shop_repository = SqlShopRepository(app.state.db_session_factory)
        app.state.product_repository = SqlProductRepository(app.state.db_session_factory)
        app.state.cart_repository = SqlCartRepository(app.state.db_session_factory)
        app.state.checkout_repository = SqlCheckoutRepository(app.state.db_session_factory)
        app.state.claim_repository = SqlClaimRepository(app.state.db_session_factory)
        app.state.delivery_repository = SqlDeliveryRepository(app.state.db_session_factory)
    app.state.entitlement_repository = (
        InMemoryEntitlementRepository()
        if app.state.settings.environment == "development"
        else SqlEntitlementRepository(app.state.db_session_factory)
    )
    app.state.public_limiter = SlidingWindowLimiter(app.state.settings.public_requests_per_minute)
    app.state.events_limiter = SlidingWindowLimiter(app.state.settings.events_batches_per_minute)
    usage_events = (
        InMemoryUsageEventRepository()
        if app.state.settings.environment == "development"
        else SqlUsageEventRepository(app.state.db_session_factory)
    )
    app.state.event_collector = EventCollector(usage_events)
    app.state.usage_retention = UsageRetentionService(
        usage_events, app.state.settings.events_retention_days, app.state.settings.cart_abandon_hours)
    app.state.shop_service = ShopService(app.state.shop_repository, app.state.integrations.diddifiles)
    app.state.wallet_repository = (
        InMemoryWalletRepository()
        if app.state.settings.environment == "development"
        else SqlWalletRepository(app.state.db_session_factory)
    )
    app.state.wallet_service = SellerWalletService(
        app.state.wallet_repository,
        app.state.shop_repository,
        funds_hold_hours=app.state.settings.seller_funds_hold_hours,
        claims=app.state.claim_repository,
    )
    app.state.rewards_bonus_service = RewardsBonusService(
        app.state.wallet_repository, app.state.shop_repository, app.state.integrations.diddirewards
    )
    app.state.withdrawal_service = WithdrawalService(
        app.state.wallet_repository,
        app.state.wallet_service,
        DiddiPayPayoutGateway(app.state.integrations.diddipay),
        app.state.claim_repository,
        minimum_xof=app.state.settings.seller_min_withdrawal_xof,
        quote_ttl_seconds=app.state.settings.seller_withdrawal_quote_ttl_seconds,
        reconciliation_interval_seconds=app.state.settings.withdrawal_reconciliation_interval_seconds or 60,
    )
    app.state.catalog_service = CatalogService(
        app.state.product_repository,
        app.state.shop_repository,
        app.state.integrations.diddifiles,
        digital_enabled=app.state.settings.digital_products_enabled,
    )
    app.state.digital_document_service = DigitalDocumentService(
        app.state.catalog_service,
        app.state.integrations.diddifiles,
        PdfiumInspector(),
        enabled=app.state.settings.digital_products_enabled,
    )
    app.state.cart_service = CartService(
        app.state.cart_repository, app.state.product_repository, app.state.entitlement_repository,
        digital_enabled=app.state.settings.digital_products_enabled,
    )
    app.state.rewards_service = RewardsService(app.state.integrations.diddirewards)
    app.state.checkout_service = CheckoutApplicationService(
        carts=app.state.cart_repository,
        products=app.state.product_repository,
        checkouts=app.state.checkout_repository,
        orders=app.state.order_repository,
        delivery_quotes=DiddiSendDeliveryQuotePort(app.state.integrations.diddisend),
        payments=DiddiPayPaymentIntentPort(app.state.integrations.diddipay),
        outbox=app.state.outbox,
        shops=app.state.shop_repository,
        rewards=app.state.rewards_service,
        seller_confirmation_hours=app.state.settings.order_seller_confirmation_hours,
        seller_commission_bps=app.state.settings.seller_commission_bps,
        diddisend_service_user_id=app.state.settings.diddisend_service_user_id,
        diddisend_sender_phone=app.state.settings.diddisend_sender_phone,
        diddisend_sender_email=app.state.settings.diddisend_sender_email,
        payment_return_url=app.state.settings.diddipay_return_url,
        payment_return_target=app.state.settings.diddipay_return_target,
        library=app.state.entitlement_repository,
        digital_enabled=app.state.settings.digital_products_enabled,
        order_events=OrderEventRecorder(usage_events),
    )
    fact_store = (
        InMemoryRewardFactStore()
        if app.state.settings.environment == "development"
        else SqlRewardFactStore(app.state.db_session_factory)
    )
    app.state.reward_fact_store = fact_store
    app.state.reward_facts = RewardFactReporter(fact_store, app.state.shop_repository)
    app.state.digital_fulfilment = DigitalFulfilment(
        app.state.order_repository,
        app.state.entitlement_repository,
        app.state.wallet_service,
        seller_release_enabled=app.state.settings.seller_release_enabled,
    )
    app.state.reader_service = ReaderService(
        app.state.entitlement_repository,
        app.state.order_repository,
        app.state.product_repository,
        DiskDocumentStore(app.state.settings.document_cache_dir, app.state.integrations.diddifiles),
        PdfiumPageRenderer(app.state.settings.reader_max_side_px),
        PageRateLimiter(app.state.settings.reader_pages_per_minute),
    )
    app.state.order_service = OrderService(
        app.state.order_repository, app.state.outbox, app.state.rewards_service, app.state.reward_facts,
        digital_delivery=app.state.digital_fulfilment,
    )
    app.state.delivery_service = DeliveryService(
        app.state.delivery_repository,
        app.state.integrations.diddisend,
        app.state.order_service,
        seller_release_enabled=app.state.settings.seller_release_enabled,
        diddisend_sender_phone=app.state.settings.diddisend_sender_phone,
        diddisend_sender_email=app.state.settings.diddisend_sender_email,
        wallet=app.state.wallet_service,
    )
    app.state.finance_service = FinanceService(
        app.state.order_service,
        app.state.claim_repository,
        app.state.integrations.diddipay,
        products=app.state.product_repository,
        delivery=app.state.integrations.diddisend,
        seller_release_enabled=app.state.settings.seller_release_enabled,
        rewards=app.state.rewards_service,
        claim_window_hours=app.state.settings.claim_window_hours,
        wallet=app.state.wallet_service,
        deliveries=app.state.delivery_repository,
    )
    app.state.communication_service = CommunicationService(app.state.integrations.diddicomms)
    app.state.audit_service = AuditService(
        None if app.state.settings.environment == "development" else app.state.db_session_factory
    )
    app.state.support_context_service = SupportContextService(
        app.state.order_service,
        app.state.delivery_repository,
        app.state.claim_repository,
        app.state.integrations.diddisupport,
    )
    app.state.admin_service = AdminService(
        app.state.order_service,
        app.state.claim_repository,
        app.state.finance_service,
        app.state.audit_service,
        app.state.delivery_repository,
    )
    background: list[asyncio.Task] = []
    try:
        settings = app.state.settings
        if settings.environment != "development":
            if settings.refund_reconciliation_interval_seconds > 0:
                background.append(asyncio.create_task(run_refund_reconciliation(
                    app.state.finance_service, settings.refund_reconciliation_interval_seconds)))
            if settings.digital_products_enabled and settings.digital_fulfilment_interval_seconds > 0:
                background.append(asyncio.create_task(run_periodically(
                    "grant-digital-access", app.state.digital_fulfilment.repair,
                    settings.digital_fulfilment_interval_seconds)))
            if settings.rewards_facts_interval_seconds > 0 and settings.diddirewards_base_url:
                sender = RewardFactSender(
                    fact_store, app.state.integrations.diddirewards,
                    retention_days=settings.rewards_facts_retention_days,
                    actions_handler=app.state.rewards_bonus_service.handle_actions,
                )
                background.append(asyncio.create_task(run_periodically(
                    "send-rewards-facts", sender.run_once, settings.rewards_facts_interval_seconds)))
            if settings.expiry_sweep_interval_seconds > 0:
                background.append(asyncio.create_task(run_periodically(
                    "expire-seller-confirmations", app.state.finance_service.expire_overdue_seller_confirmations,
                    settings.expiry_sweep_interval_seconds)))
            if settings.expiry_sweep_interval_seconds > 0 and settings.unpaid_order_expiry_minutes > 0:
                expiry = UnpaidOrderExpiryService(
                    app.state.order_repository, app.state.checkout_service, app.state.order_service,
                    DiddiPayPaymentIntentPort(app.state.integrations.diddipay),
                    settings.unpaid_order_expiry_minutes,
                )
                background.append(asyncio.create_task(run_periodically(
                    "expire-unpaid-orders", expiry.expire_unpaid, settings.expiry_sweep_interval_seconds)))
            if settings.withdrawal_reconciliation_interval_seconds > 0:
                background.append(asyncio.create_task(run_periodically(
                    "reconcile-withdrawals", app.state.withdrawal_service.reconcile_due,
                    settings.withdrawal_reconciliation_interval_seconds)))
            if settings.rewards_actions_interval_seconds > 0 and settings.diddirewards_base_url:
                background.append(asyncio.create_task(run_periodically(
                    "credit-rewards-bonuses", app.state.rewards_bonus_service.process_pending,
                    settings.rewards_actions_interval_seconds)))
            background.extend(_housekeeping_tasks(app, settings))
        yield
    finally:
        for task in background:
            task.cancel()
        for task in background:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        app.state.telemetry.shutdown()
        await app.state.redis.aclose()
        await app.state.db_engine.dispose()
    if isinstance(app.state.outbox, list):
        app.state.outbox.clear()
