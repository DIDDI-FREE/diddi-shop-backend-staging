"""Ticket 244: errors of other services are normalised and always carry X-Request-ID."""
import httpx
import pytest
from fastapi import FastAPI

from app_base.core.middleware import CorrelationMiddleware
from app_base.main import app as real_app
from app_base.main import handle_upstream_error


def _app(raiser):
    app = FastAPI()
    app.add_middleware(CorrelationMiddleware)
    app.add_exception_handler(httpx.HTTPStatusError, handle_upstream_error)

    @app.get("/boom")
    async def boom():
        raiser()

    return app


def _upstream(status):
    def raise_it():
        request = httpx.Request("POST", "https://files.example/v1/files")
        raise httpx.HTTPStatusError("x", request=request, response=httpx.Response(status, request=request, text="secret body"))
    return raise_it


async def _get(app, headers=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app, raise_app_exceptions=False),
                                 base_url="https://shop.test") as client:
        return await client.get("/boom", headers=headers or {})


@pytest.mark.asyncio
@pytest.mark.parametrize("upstream,status,code", [
    (404, 404, "NOT_FOUND"), (409, 409, "CONFLICT"), (422, 502, "UPSTREAM_ERROR"),
    (403, 502, "UPSTREAM_ERROR"), (503, 502, "UPSTREAM_ERROR"),
])
async def test_upstream_http_error_becomes_json_with_request_id(upstream, status, code):
    response = await _get(_app(_upstream(upstream)), {"X-Request-ID": "req-1"})
    assert response.status_code == status
    assert response.json()["error"] == code
    assert response.json()["details"] == {"upstream_status": upstream}
    assert "secret body" not in response.text
    assert response.headers["X-Request-ID"] == "req-1"


@pytest.mark.asyncio
async def test_unexpected_error_is_json_500_with_request_id_and_no_internals():
    def fail():
        raise RuntimeError("database password leaked")
    response = await _get(_app(fail))
    assert response.status_code == 500
    assert response.json() == {"error": "INTERNAL_ERROR", "message": "internal server error"}
    assert response.headers["X-Request-ID"]
    assert "leaked" not in response.text


def test_real_app_registers_the_upstream_handler():
    assert httpx.HTTPStatusError in real_app.exception_handlers
