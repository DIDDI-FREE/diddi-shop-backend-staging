import logging
from datetime import UTC, datetime
from hmac import compare_digest

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST

from app_base.core.api_contracts import ObservabilityHealthResponse
from app_base.core.auth_deps import Actor, current_service_actor
from app_base.core.metrics import render, set_queue

logger = logging.getLogger("diddi_shop.metrics")
router = APIRouter(prefix="/internal/v1/observability", tags=["observability"])
metrics_router = APIRouter(tags=["observability"])


@router.get("/health", response_model=ObservabilityHealthResponse)
async def health(request: Request, _actor: Actor = Depends(current_service_actor)):
    runtime = getattr(request.app.state, "telemetry", None)
    return {
        "service": "diddishop",
        "status": "ok",
        "telemetry": runtime.stats.snapshot() if runtime is not None else {},
    }


async def _measure_queues(request: Request) -> None:
    try:
        pending, failed, oldest = await request.app.state.reward_fact_store.queue_state()
    except Exception:
        logger.exception("metrics.queue_unreadable")  # the rest of the scrape still answers
        return
    if oldest is not None and oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=UTC)
    age = (datetime.now(UTC) - oldest).total_seconds() if oldest else 0
    set_queue("rewards_facts", pending=pending, oldest_age_seconds=age, dead_letter=failed)


@metrics_router.get("/metrics", include_in_schema=False)
async def metrics(request: Request, authorization: str | None = Header(default=None)):
    """Prometheus scrape. Its own token: neither a user nor a service token opens it."""
    token = request.app.state.settings.metrics_bearer_token
    if not token:
        raise HTTPException(status_code=503, detail="metrics are not configured")
    if not compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(status_code=401, detail="invalid scrape token")
    await _measure_queues(request)
    telemetry = getattr(request.app.state, "telemetry", None)
    stats = telemetry.stats.snapshot() if telemetry is not None else None
    return Response(render(stats), media_type=CONTENT_TYPE_LATEST)
