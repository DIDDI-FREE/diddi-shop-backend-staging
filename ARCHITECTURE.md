# Architecture — diddi-shop

> Inside view of this module. Read this before touching code.
> Last checked against code: 2026-12-03 (main 71b6c89, branch chore/235-onboarding-and-architecture-guard). Anything not checked is marked "not verified".

## 1. Purpose
DiddiShop is the marketplace backend of DiddiFree: shops, catalogue and stock, multi-shop cart, checkout, orders and their state machine, claims and refunds. It does NOT move money (DiddiPay does), deliver (DiddiSend does), store files (DiddiFiles does) or define campaigns (DiddiRewards does). Specs: `DiddiShop — Specs backend du MVP v1.1 — cadrage.md`, `IMPLEMENTATION_PLAN.md`.

## 2. Stack
Python 3.12, FastAPI, SQLAlchemy 2 async (PostgreSQL; SQLite in tests), Alembic, Redis (outbox and workers), PyJWT (DiddiFreeID JWKS), httpx adapters, OpenTelemetry (OTLP to DiddiObserve). Docs: MkDocs in `docs/`.

## 3. Layout
- `app_base/main.py`: FastAPI app, error handlers, routers.
- `app_base/core/`: settings, lifespan, dependency injection, auth (`auth_deps.py`), middleware, SQL repositories, outbox/inbox, API schemas (`api_contracts.py`).
- `app_base/modules/<module>/`: shops, catalog, cart, checkout, orders, claims, delivery, rewards, campaigns, comms, support, observability, audit, admin. Every module follows the skeleton layers: `domain/entities.py`, `application/{ports,use_cases}.py`, `infra/repositories.py`, `presentation/{router,schemas}.py` (only the layers a module needs). `modules/finance/` and `modules/webhooks/` are modules like the others.
- `app_base/integrations/`: one HTTP adapter per external service (DiddiPay, DiddiSend, DiddiFiles, DiddiRewards, DiddiComms, DiddiSupport, DiddiObserve, DiddiFreeID).
- `app_base/shared_kernel/`: money (XOF whole francs), currency, event contracts.
- `app_base/workers/`: inbound events, outbox publishing.
- `alembic/`: migrations. `tests/`: pytest. `docs/`: contracts, decisions (`docs/decisions/DECISIONS.md`), runbook.

## 4. Layers and rules
Dependencies go inward: presentation → application → domain; infra implements the ports of the module. Business code (domain, application) must not import `sqlalchemy`, `redis`, `httpx`, `requests` or `fastapi` (standard section 9). `finance/application/use_cases.py` still has 3 late imports (ruff E402) and `observability/application/use_cases.py` reads the correlation: both are baseline (see section 9).

## 5. Main flows
1. Checkout: `modules/checkout/presentation/router.py` → `application/checkout_service.py` (stock decrement, Rewards reserve, one order per shop) → DiddiPay PaymentIntent.
2. Payment callback: `modules/webhooks/presentation/router.py` (signature, inbox) → `orders/application/services.py` `apply_payment_event` → TO_CONFIRM, or CANCELLED on failure.
3. Fulfilment: seller confirm → ready (`orders/presentation/router.py`) → `delivery/application/use_cases.py` creates the DiddiSend delivery (stores the delivery PIN as `dropoff_code` once merged, ticket 247).
4. Delivery events: `modules/webhooks/presentation/router.py` → `delivery/application/use_cases.py` `apply_event` → order transitions; failure goes to `modules/finance/application/use_cases.py`.
5. Cancel / claim / refund: `modules/claims/presentation/router.py` → `modules/finance/application/use_cases.py` → DiddiPay refund.

## 6. Data
PostgreSQL, one JSON payload per aggregate in `core/business_models.py` and `core/platform_models.py`; migrations in `alembic/versions`. Schema owner: this repo.

## 7. Run and test
- Tests: `python -m pytest -q` (Python 3.12). Lint: `ruff check .`.
- Migrations: `alembic upgrade head`. Compose files: `docker-compose*.yml` (deploy is manual, never from an agent).

## 8. Critical zones — ask before editing
| Path | Why it is critical | What breaks if changed wrongly |
|---|---|---|
| `app_base/core/auth_deps.py`, `core/webhook_auth.py` | JWT and webhook signature checks | access to operator/admin routes, forged callbacks |
| `app_base/modules/finance/`, `integrations/diddipay.py` | refunds, releases, money | wrong or duplicated refunds |
| `app_base/core/api_contracts.py`, `docs/api/` | public contract used by the frontend | frontend and other modules |
| `alembic/versions/` | database schema | data loss on deploy |
| `docker-compose*.yml`, `Dockerfile*` | staging/prod deployment | outage |

Proposed by the agent, to be confirmed by the human (the list above is not yet approved).

## 9. Known debt and traps
- Architecture guard (ticket 235): `ruff check .` with the standard rules and `tests/test_architecture.py`; baseline in `pyproject.toml` (`per-file-ignores`, "baseline" block) and `tests/architecture_baseline.txt`. Only shrink these.
- `tests/test_architecture_skeleton.py` (older) checks that the planned modules and adapters exist; `test_architecture.py` checks import rules, settings reads, blocking I/O and file size.
- Differences left with the service skeleton (clean-up later): `core/observability/` is one `__init__.py` (the skeleton splits it into context, logging, tracing...); pure outbox types are in `shared_kernel/events/outbox.py` and not `shared_kernel/infra/events/` because application code imports them; the SQL outbox/inbox are in `core/durable_stores.py`, no `publisher.py`; `core/idempotency.py`, `core/redis_*.py`, `core/middleware.py` and `core/request_context.py` are not split like `shared_kernel/idempotency.py`, `infra/` and `observability/`; `orders/domain/interfaces.py` holds ports (skeleton: `application/ports.py`).
- The cart is never emptied by checkout (a failed payment is retried as a new checkout).

## 10. Graph
`graphify-out/GRAPH_REPORT.md` = overview (not generated yet in this repo: not verified). Ask the graph instead of re-reading files:
`graphify query "<question>"`, `graphify explain "<Symbol>"`, `graphify path "A" "B"`.
