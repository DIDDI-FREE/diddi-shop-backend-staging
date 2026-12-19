"""The web site can read the request id the API sends back."""
from fastapi.testclient import TestClient

from app_base.main import app


def test_a_browser_may_read_the_request_id_header():
    client = TestClient(app)
    reply = client.get("/health", headers={"Origin": "https://shop.diddifree.com"})
    exposed = {name.strip().lower() for name in reply.headers["access-control-expose-headers"].split(",")}
    assert {"x-request-id", "idempotency-replayed"} <= exposed
