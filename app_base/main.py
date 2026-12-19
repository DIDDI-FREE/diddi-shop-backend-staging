import logging

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware
from sqlalchemy import text
from starlette.middleware.cors import CORSMiddleware

from app_base.core.api_contracts import HealthResponse, ReadinessResponse
from app_base.core.errors import DiddiShopError
from app_base.core.lifespan import lifespan
from app_base.core.middleware import CorrelationMiddleware
from app_base.modules.admin.presentation.router import router as admin_router
from app_base.modules.campaigns.presentation.router import router as campaigns_router
from app_base.modules.cart.presentation.router import router as cart_router
from app_base.modules.catalog.presentation.router import router as catalog_router
from app_base.modules.checkout.presentation.return_router import router as payment_return_router
from app_base.modules.checkout.presentation.router import router as checkout_router
from app_base.modules.claims.presentation.router import router as claims_router
from app_base.modules.comms.presentation.router import router as comms_router
from app_base.modules.delivery.presentation.router import router as delivery_router
from app_base.modules.analytics.presentation.router import router as events_router
from app_base.modules.library.presentation.router import router as library_router
from app_base.modules.observability.presentation.router import metrics_router
from app_base.modules.observability.presentation.router import router as observability_router
from app_base.modules.orders.presentation.router import router as orders_router
from app_base.modules.orders.presentation.router import seller_router as seller_orders_router
from app_base.modules.rewards.presentation.router import router as rewards_router
from app_base.modules.shops.presentation.router import admin_router as shops_admin_router
from app_base.modules.shops.presentation.router import router as shops_router
from app_base.modules.support.presentation.router import router as support_router
from app_base.modules.wallet.presentation.router import admin_router as wallet_admin_router
from app_base.modules.wallet.presentation.router import router as wallet_router
from app_base.modules.webhooks.presentation.router import router as webhooks_router

logger = logging.getLogger("diddi_shop.api")

app = FastAPI(title="DiddiShop", version="0.1.0", lifespan=lifespan)
app.add_middleware(CorrelationMiddleware)
# Added after correlation so the incoming span is current while application
# middleware and route handlers emit logs. It also propagates traceparent on
# incoming requests without exposing request bodies or authentication headers.
app.add_middleware(OpenTelemetryMiddleware)
# The web frontend is served from a DiddiFree subdomain and local development
# uses localhost. Keep the allow-list origin-based instead of using '*', so the
# browser may send Authorization headers without exposing the API to arbitrary
# origins. Credentials are not enabled because authentication uses Bearer JWTs.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://([a-z0-9-]+\.)+diddifree\.com(?::\d+)?$|^https?://localhost(?::\d+)?$",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Idempotency-Replayed", "X-Request-ID", "X-Correlation-ID"],
)


@app.exception_handler(DiddiShopError)
async def handle_domain_error(_request: Request, exc: DiddiShopError):
    content = {"error": exc.code, "message": str(exc)}
    if exc.details is not None:
        content["details"] = exc.details
    return JSONResponse(status_code=exc.status_code, content=content)


# What the client is told when another service answers with an HTTP error. The
# body of the upstream answer is never forwarded.
_UPSTREAM_ERRORS = {
    404: (404, "NOT_FOUND", "the requested resource was not found"),
    409: (409, "CONFLICT", "the request conflicts with the current state"),
}


@app.exception_handler(httpx.HTTPStatusError)
async def handle_upstream_error(_request: Request, exc: httpx.HTTPStatusError):
    upstream_status = exc.response.status_code
    status_code, code, message = _UPSTREAM_ERRORS.get(
        upstream_status, (502, "UPSTREAM_ERROR", "a dependent service refused or failed the request"),
    )
    logger.warning(
        "Upstream HTTP error",
        extra={"upstream_status": upstream_status, "upstream_host": exc.request.url.host},
    )
    return JSONResponse(
        status_code=status_code,
        content={"error": code, "message": message, "details": {"upstream_status": upstream_status}},
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_error(_request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "error": "VALIDATION_ERROR", "message": "request validation failed",
            "details": jsonable_encoder(exc.errors(), custom_encoder={ValueError: str}),
        },
    )


@app.exception_handler(HTTPException)
async def handle_http_error(_request: Request, exc: HTTPException):
    code_by_status = {
        401: "UNAUTHENTICATED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        409: "CONFLICT",
        429: "RATE_LIMITED",
    }
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": code_by_status.get(exc.status_code, "HTTP_ERROR"),
            "message": str(exc.detail),
        },
        headers=exc.headers,
    )

app.include_router(orders_router)
app.include_router(seller_orders_router)
app.include_router(shops_router)
app.include_router(catalog_router)
app.include_router(cart_router)
app.include_router(checkout_router)
app.include_router(payment_return_router)
app.include_router(delivery_router)
app.include_router(claims_router)
app.include_router(admin_router)
app.include_router(campaigns_router)
app.include_router(comms_router)
app.include_router(observability_router)
app.include_router(metrics_router)
app.include_router(library_router)
app.include_router(events_router)
app.include_router(rewards_router)
app.include_router(support_router)
app.include_router(wallet_router)
app.include_router(wallet_admin_router)
app.include_router(shops_admin_router)
app.include_router(webhooks_router)


@app.get("/health", tags=["health"], response_model=HealthResponse)
async def health():
    return {"service": "diddishop", "status": "ok"}


@app.get("/ready", tags=["health"], response_model=ReadinessResponse)
async def ready(request: Request):
    dependencies = {"postgres": "unknown", "redis": "unknown"}
    try:
        async with request.app.state.db_engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        dependencies["postgres"] = "ok"
    except Exception:
        dependencies["postgres"] = "error"
    try:
        await request.app.state.redis.ping()
        dependencies["redis"] = "ok"
    except Exception:
        dependencies["redis"] = "error"
    status = "ready" if all(value == "ok" for value in dependencies.values()) else "not_ready"
    return {"service": "diddishop", "status": status, "dependencies": dependencies}
