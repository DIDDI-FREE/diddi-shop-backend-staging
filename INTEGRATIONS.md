# Integrations — diddi-shop

> Outside view: how this module talks to the other DiddiFree modules.
> Everything in "Exposes" is a **contract**. Changing it follows the contract-change rule in `coord/PROTOCOL.md`.
> Last checked against code: 2026-12-10 (`main` `4d1e8d2`, PR #18). Mark anything unsure as "not verified".

DiddiShop is the marketplace backend: shops, catalogue, cart, checkout, orders, claims, deliveries (through DiddiSend), payments (through DiddiPay), and since December 2026 a **seller wallet per shop**. It owns no money movement itself: DiddiPay collects and pays out, DiddiShop keeps the ledger of what each shop is owed.

## 1. Exposes (others depend on this)

### HTTP / WebSocket APIs
| Endpoint or group | Auth (user JWT / S2S / none) | Known consumers | Defined in (file) |
|---|---|---|---|
| `GET /health`, `GET /ready` | none | Portainer / health checks | `app_base/main.py` |
| `GET /payments/return` | none (browser return page, **not** a proof of payment: only the DiddiPay status counts) | the buyer's browser, sent there by DiddiPay | `modules/checkout/presentation/return_router.py` |
| `/v1/shops` (create, `mine`, update, read) | user JWT (shop owner); `GET /v1/shops/{id}` public | none found (see Open questions) | `modules/shops/presentation/router.py` |
| `/v1/catalog/*` (categories, products, photos, publish, pause, retire) | public reads; seller writes need a user JWT | none found | `modules/catalog/presentation/router.py` |
| `/v1/cart`, `/v1/checkouts` (quote, create, retry, read) | user JWT (buyer) | none found | `modules/cart/`, `modules/checkout/presentation/router.py` |
| `/v1/orders` (list, `seller/to-confirm`, read, confirm, ready, transitions); `/v1/seller/shops/{shop_id}/orders` (the owner's list by status) | user JWT (buyer or the shop owner) | none found | `modules/orders/presentation/router.py` |
| `/v1/claims/*`, `/v1/deliveries/orders/{id}` | user JWT; claim decision is for an operator | none found | `modules/claims/`, `modules/delivery/presentation/router.py` |
| `GET /v1/campaigns/active` | none (public). **A stub**: always answers `{"items": [], "source": "diddirewards", "mode": "projection_not_configured"}` | none found | `modules/campaigns/presentation/router.py` |
| `/v1/seller/shops/{shop_id}/wallet` and `/wallet/entries`, `/wallet/beneficiary`, `/wallet/withdrawal-quotes`, `/wallet/withdrawals[/{id}]` | user JWT, **only the shop owner** (409 `CONFLICT` otherwise) | none found: no screen exists yet | `modules/wallet/presentation/router.py` |
| `/v1/admin/shop/*` (`capabilities`, `orders/{id}`, `claims/{id}/decision`, `seller-wallets`) | token whose type is `admin`, `support` or `service`. **No scope is checked** | none found: `diddi-admin` has no DiddiShop module | `modules/admin/presentation/router.py`, `modules/wallet/presentation/router.py` |
| `/internal/v1/support/orders/{order_id}/context`, `.../context/live`, `.../cases` | S2S: a DiddiFreeID service principal only (no scope check) | `diddi-support` (`infrastructure/context/http.py`, path template read in its tests) | `modules/support/presentation/router.py` |
| `POST /internal/v1/webhooks/diddipay`, `POST /internal/v1/webhooks/diddisend` | HMAC-SHA256 of the raw body: headers `X-DiddiPay-Signature`, `X-DiddiSend-Signature` (`sha256=` prefix optional); secrets `DIDDI_SHOP_DIDDIPAY_WEBHOOK_SECRET`, `DIDDI_SHOP_DIDDISEND_WEBHOOK_SECRET` | `diddi-pay-backend` (`PAYMENT_CALLBACK_TARGETS`), `diddi-send` (its origin webhook worker) | `modules/webhooks/presentation/router.py` |
| `GET /internal/v1/{comms,observability,rewards}/health` | not read | none known | `modules/*/presentation/router.py` |

Contract source of truth: `/openapi.json` of the running service (53 routes on 2026-12-10), `docs/api/ROUTE_REFERENCE.md` (every route, bodies, error codes) and `docs/api/API_CONTRACT.md`.

### Events published
| Stream / topic | Event name | Payload defined in | Known consumers |
|---|---|---|---|
| SQL table `outbox_events` | `order.created`, `order.<status>`, `checkout.created` | `modules/orders/application/services.py`, `modules/checkout/application/` | **none, and nothing publishes the table**: the publisher (`workers/outbox_publisher.py`) is not started, rows only accumulate (decision pending, see Open questions) |

Facts for DiddiRewards are not an event stream: they are sent by HTTP (section 2).

### Other (tokens, JWKS, shared files, packages)
| What | Known consumers | Defined in |
|---|---|---|
| Audience `diddishop` for service tokens (`DIDDI_SHOP_JWT_AUDIENCE`) | `diddi-support`, `diddi-admin` (not verified) | `core/auth_deps.py` |
| Business references: payments `diddishop:checkout:<checkout_id>`; withdrawals `diddishop:shop:<shop_id>:withdrawal:<withdrawal_id>`; fact ids `diddishop:order.<type>:<order_id>` | `diddi-pay-backend`, `diddi-rewards` | `modules/checkout/`, `modules/wallet/application/withdrawals.py`, `modules/rewards/application/facts.py` |
| Operator command `python -m app_base.workers.backfill_seller_wallets` (dry run by default) | the human who runs the stack | `workers/backfill_seller_wallets.py`, `docs/operations/seller-wallet-backfill.md` |
| Deploy parameters (wallet, loops, expiry) | the human (Portainer) | `docker-compose.yml` |

## 2. Consumes (this module depends on others)

### Calls to other modules
| Module (repo) | What is called | Why | Client code (file) | Config / env var | If it is down |
|---|---|---|---|---|---|
| DiddiFreeID (`diddifree-auth`) | `GET` JWKS (verify user and service tokens); `POST /identity/v1/auth/service/token` (client credentials, header `X-Client-ID`, one token per target) | Authenticate callers; authenticate to every other module | `core/auth_deps.py`, `integrations/auth.py`, `integrations/diddifreeid.py` | `DIDDI_SHOP_DIDDIFREEID_BASE_URL`, `..._JWKS_URL`, `..._ISSUER`, `..._SERVICE_TOKEN_URL`, `DIDDI_SHOP_SERVICE_CLIENT_IDS`, `DIDDI_SHOP_SERVICE_CLIENT_SECRETS` | Cached keys keep working; an uncached key gives 401. No token: outbound calls fail |
| DiddiPay (`diddi-pay-backend`) | `POST /payment-intents`; `POST /payment-intents/{id}/cancel`; `GET /payment-intents/{id}`; `POST /payment-intents/{id}/refunds`; `POST /payouts` (gross `amount` + `expected_fee`); `GET /payouts/fee-quote`; `GET /payouts/{id}`; `GET /payouts?business_reference=` | Buyer payment, cancel of an unpaid order, refunds, seller withdrawals | `integrations/diddipay.py`, `integrations/checkout_ports.py`, `integrations/payout_gateway.py` | `DIDDI_SHOP_DIDDIPAY_BASE_URL`, `DIDDI_SHOP_DIDDIPAY_RETURN_URL`, `DIDDI_SHOP_DIDDIPAY_RETURN_TARGET` | Checkout cannot start a payment (error to the buyer). A refund or payout that got no answer stays pending and a loop (60 s) reads it back: nothing is lost |
| DiddiSend (`diddi-send`) | `POST /v1/deliveries/quote`; `POST /v1/deliveries`; `POST /v1/deliveries/{id}/cancel` | Delivery price, creating and cancelling the delivery | `integrations/diddisend.py` | `DIDDI_SHOP_DIDDISEND_BASE_URL`, `DIDDISEND_CLIENT_ID`, `DIDDISEND_CLIENT_SECRET`, `DIDDISEND_AUDIENCE`, `DIDDISEND_ORIGIN_SERVICE`, `DIDDISEND_SERVICE_USER_ID`, `DIDDISEND_SENDER_PHONE`, `DIDDISEND_SENDER_EMAIL` | Checkout has no delivery price (error); a delivery that cannot be created is retried by the seller action |
| DiddiRewards (`diddi-rewards`) | `POST /internal/v1/rewards/integrations/diddishop/benefits/{quote,reserve,confirm,release,correct}`; **`POST .../facts`**; `GET .../actions?status=pending`; `POST .../actions/{id}/done` | Discounts at checkout; report order facts (`order.paid` at delivery, `order.refunded`, `order.cancelled`); credit bonuses into seller wallets | `integrations/diddirewards.py`, `modules/rewards/application/` | `DIDDI_SHOP_DIDDIREWARDS_BASE_URL`, `DIDDI_SHOP_REWARDS_FACTS_*`, `DIDDI_SHOP_REWARDS_ACTIONS_INTERVAL_SECONDS` | Checkout without a discount. Facts wait in table `rewards_fact_outbox` and are retried (5 s up to 5 min), never dropped; a refused one (4xx) is marked `failed` |
| DiddiFiles (`diddi-files`) | `POST /v1/files/upload-session`; `POST /v1/files/{id}/confirm`; `GET /v1/files/{id}`; `POST .../download-url`; `GET .../public-url` | Product photos, claim evidence, digital documents (read by Shop through the signed URL) | `integrations/diddifiles.py` | `DIDDI_SHOP_DIDDIFILES_BASE_URL`, `DIDDI_SHOP_DIDDIFILES_S3_ENDPOINT` | No photo upload |
| DiddiSupport (`diddi-support`) | `POST /support/v1/internal/cases`; `GET /support/v1/internal/context/{origin}/{type}/{id}` | Open a support case; read support context | `integrations/diddisupport.py` | `DIDDI_SHOP_DIDDISUPPORT_BASE_URL` | Support actions unavailable |
| DiddiComms (`diddi-comms`) | `POST /comms/v1/tasks/{owner}/{type}/{id}/conversation` (opens a conversation, **sends no notification**) | Intended: order conversation. **Dead code today: the client is built at start-up but no route or job calls it** | `integrations/diddicomms.py`, `modules/comms/application/use_cases.py` | `DIDDI_SHOP_DIDDICOMMS_BASE_URL` | Nothing: it is never called |
| DiddiObserve (`diddi-observe`) | OTLP export (logs, traces) | Observability | `core/telemetry.py` | `DIDDI_SHOP_DIDDIOBSERVE_BASE_URL`, `OTEL_*` | Telemetry lost, service unaffected |
| DiddiObserve (inbound) | `GET /metrics` (Prometheus scrape) | Metrics | `modules/observability/presentation/router.py`, `core/metrics.py` | `METRICS_BEARER_TOKEN` | No metrics in Grafana |

### Events consumed
| Stream / topic | Event | From (repo) | Handler (file) |
|---|---|---|---|
| Signed HTTP callback | `payment.succeeded`, `payment.failed`, `payment.cancelled` (a late `payment.succeeded` after a cancel is refunded, never held) | `diddi-pay-backend` | `modules/webhooks/presentation/router.py`, `modules/orders/application/services.py`, `modules/checkout/application/checkout_service.py` |
| Signed HTTP callback | `diddipay.refund.succeeded.v1` (settles the order), `diddipay.refund.failed.v1` (order stays `REFUND_PENDING`, marked for support), `diddipay.refund.unknown.v1` (ignored). `payment.refunded` is never sent by DiddiPay | `diddi-pay-backend` | `modules/webhooks/presentation/router.py`, `modules/finance/application/use_cases.py` (`handle_refund_event`) |
| Signed HTTP callback | `payout.pending`, `.processing`, `.succeeded`, `.failed`, `.disputed` (seller withdrawals) | `diddi-pay-backend` | `modules/wallet/application/withdrawals.py` (`handle_payout_event`) |
| Signed HTTP callback | `delivery.created`, `assigned`, `picked_up`, `in_transit`, `delivered`, `failed`, `returned`, `cancelled`, `no_courier_found` (any other type: 409) | `diddi-send` | `modules/webhooks/presentation/router.py`, `modules/delivery/application/use_cases.py` |

### External services (not DiddiFree)
| Service | Used for | Config / env var |
|---|---|---|
| PostgreSQL 16 | Orders, wallet, ledger, outbox, idempotency | `DIDDI_SHOP_DATABASE_URL` (migrations `0001`..`0005`, Alembic) |
| Redis | Created at start-up and pinged by `GET /ready`; **no feature found that stores or reads data in it** | `DIDDI_SHOP_REDIS_URL` |

## 3. Auth between modules
Env var names only, never values.

- **Callers of DiddiShop.** Users: a DiddiFreeID JWT checked locally against the JWKS (RS256, issuer `DIDDI_SHOP_DIDDIFREEID_ISSUER`); user tokens carry no audience, service tokens must name `diddishop`. The role comes from the single `role` claim (`admin` and `backoffice` give an admin actor, `support`, `service`). Internal routes accept only a service principal. DiddiPay and DiddiSend callbacks are signed with a shared secret (above). **No incoming scope is checked** on admin or support routes today.
- **DiddiShop as a caller.** One DiddiFreeID client per target, from the JSON maps `DIDDI_SHOP_SERVICE_CLIENT_IDS` and `DIDDI_SHOP_SERVICE_CLIENT_SECRETS` (keys `diddipay`, `diddisend`, `diddifiles`, `diddirewards`, `diddicomms`, `diddisupport`); a token is cached per target and asks the scopes in `core/service_scopes.py`: DiddiPay `payment-intents:read|write|refund` and `payouts:read|write`; DiddiSend `deliveries:quote|create|read|cancel`; DiddiFiles `files:read|write`; DiddiRewards `benefits:quote|reserve|consume|correct`, `campaigns:read`, `facts:report`. Staging: two DiddiShop clients target DiddiRewards and both have `facts:report` (ticket 321); the DiddiPay client has the payout scopes (ticket 324). Rewards expects the token claim `service` to be `diddishop` (ticket 320 reply; **not verified** on the real token).
- DiddiObserve is authenticated by its own OTLP credential, not by DiddiFreeID.

## 4. If you change X, tell Y
| If you change... | These repos must know | How they are affected |
|---|---|---|
| Any `/v1/*` route, body or error code, or `OrderResponse` | `diddifree-frontend` (no DiddiShop package yet), `diddi-admin` | Screens built on it break |
| `/internal/v1/support/orders/*` | `diddi-support` | Support context and cases fail |
| Webhook paths, signature, or the events Shop handles | `diddi-pay-backend`, `diddi-send` | Payments, refunds, payouts or deliveries stay pending on Shop's side |
| Business reference formats (`diddishop:checkout:`, `diddishop:shop:...:withdrawal:`) | `diddi-pay-backend` | Callbacks cannot be matched to a checkout or withdrawal |
| Fact shapes or ids (`diddishop:order.paid:...`) or the bonus confirmation | `diddi-rewards` | Referrals and bonuses are miscounted or never paid |
| Service client names in `SERVICE_CLIENT_IDS` | `diddifree-auth`, `diddi-pay-backend` (`PAYMENT_SERVICE_CLIENT_IDS`, `PAYMENT_CALLBACK_TARGETS`), `diddi-rewards` | 401/403, or callbacks that are never delivered |
| The commission, hold, fee or minimum settings (Portainer variables) | the human, and the tester (ticket 421) | Amounts credited and withdrawn change; only new orders get a new commission |

## 5. Open questions
- **No consumer found for the buyer and seller APIs.** `diddifree-frontend` has no DiddiShop package (its spec calls DiddiShop out of scope), and `diddi-admin` has no DiddiShop module. Who builds the screens is not decided (tickets sent to the PM, the frontend and the admin).
- **The outbox is written and never published.** No consumer exists; Rewards facts go by HTTP instead. Decision on keeping or purging `outbox_events` is still open.
- **Scope names toward DiddiRewards.** DiddiShop asks `benefits:consume` and `benefits:correct` but calls routes named `confirm` and `release`: the scope check on their side is **not verified**.
- **Admin and support routes check no scope.** Any service principal passes; whether to require scopes is open.
- **`GET /v1/campaigns/active` is a stub** (always an empty list). Showing active campaigns to buyers needs a real source at DiddiRewards.
- **DiddiComms is not used**: no order notification or conversation is ever sent. Notifying sellers (withdrawal done, bonus received) is not planned yet.
- **Redis** only answers the readiness probe; whether to keep it is open.
- **Real flows are not verified on staging:** seller withdrawals through DiddiPay payouts, facts and bonuses at DiddiRewards, refund result events (ticket 421 asks the tester). Production is not checked at all.
- The **withdrawal fee** is DiddiPay's (ticket 429): Shop quotes it through `GET /payouts/fee-quote`, never computes it. Until DiddiPay deploys that endpoint, quotes and withdrawals answer `WITHDRAWAL_FEE_UNAVAILABLE` (502). The withdrawal **minimum** stays Shop's own.
