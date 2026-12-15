import logging
from time import monotonic
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app_base.core.metrics import observe_http
from app_base.core.observability import log_event
from app_base.core.request_context import RequestContext, set_request_context

logger = logging.getLogger("diddi_shop.api")


def _route_template(request: Request) -> str | None:
    return getattr(request.scope.get("route"), "path", None)


class CorrelationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        started = monotonic()
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        correlation_id = request.headers.get("X-Correlation-ID") or request_id
        set_request_context(RequestContext(request_id=request_id, correlation_id=correlation_id))
        try:
            response = await call_next(request)
        except Exception:
            observe_http(request.method, _route_template(request), 500, monotonic() - started)
            log_event(
                "http.request",
                message="request failed",
                method=request.method,
                status="error",
                duration_ms=round((monotonic() - started) * 1000),
            )
            logger.exception("Unhandled error", extra={"request_id": request_id})
            # Answer here, inside the correlation scope, so even an unexpected
            # failure is JSON and carries the request id (never the exception text).
            return JSONResponse(
                status_code=500,
                content={"error": "INTERNAL_ERROR", "message": "internal server error"},
                headers={"X-Request-ID": request_id, "X-Correlation-ID": correlation_id},
            )
        observe_http(request.method, _route_template(request), response.status_code, monotonic() - started)
        route_template = _route_template(request) or request.scope.get("path", "unknown")
        log_event(
            "http.request",
            message="request completed",
            method=request.method,
            route=route_template,
            status_code=response.status_code,
            duration_ms=round((monotonic() - started) * 1000),
        )
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Correlation-ID"] = correlation_id
        return response
