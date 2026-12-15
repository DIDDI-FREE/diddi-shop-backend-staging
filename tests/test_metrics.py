"""Ticket 501: /metrics for DiddiObserve, protected by a dedicated token, with bounded labels only."""

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core import metrics
from app_base.core.platform_models import RewardFactModel
from app_base.integrations.base import ServiceAdapter
from app_base.main import app
from app_base.modules.rewards.domain.facts import RewardFactRecord
from app_base.modules.rewards.infra.facts_store import SqlRewardFactStore
from app_base.workers.periodic import run_periodically


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        previous = app.state.settings.metrics_bearer_token
        app.state.settings.metrics_bearer_token = "scrape-token"
        yield test_client
        app.state.settings.metrics_bearer_token = previous


def _scrape(client) -> str:
    response = client.get("/metrics", headers={"Authorization": "Bearer scrape-token"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    return response.text


def test_without_a_configured_secret_the_route_is_unavailable(client):
    app.state.settings.metrics_bearer_token = ""
    assert client.get("/metrics", headers={"Authorization": "Bearer "}).status_code == 503


@pytest.mark.parametrize("header", [None, "Bearer wrong", "scrape-token", "Basic scrape-token"])
def test_a_missing_or_wrong_token_is_refused(client, header):
    headers = {"Authorization": header} if header else {}
    assert client.get("/metrics", headers=headers).status_code == 401


def test_requests_are_counted_by_route_template_never_by_id(client):
    client.get("/v1/shops/11111111-2222-3333-4444-555555555555")
    client.get("/nothing/here/98765")
    text = _scrape(client)
    assert 'diddi_http_server_requests_total{method="GET",route="/v1/shops/{shop_id}",status_code="404"}' in text
    assert 'route="/_unmatched"' in text
    assert "11111111-2222" not in text and "98765" not in text
    assert 'diddi_http_server_request_duration_seconds_bucket{le="0.005"' in text


@pytest.mark.asyncio
async def test_outbound_calls_are_counted_by_dependency_and_outcome():
    transport = httpx.MockTransport(lambda _request: httpx.Response(503))
    adapter = ServiceAdapter(base_url="https://pay.test", audience="diddipay-test", transport=transport)
    await adapter.request("GET", "/payment-intents/abc123")
    text = metrics.render().decode()
    assert 'diddi_dependency_requests_total{dependency="diddipay-test",operation="GET",outcome="server_error"} 1.0' in text
    assert "abc123" not in text


@pytest.mark.asyncio
async def test_a_background_job_cycle_is_counted_with_its_outcome():
    class Stop(BaseException):
        pass

    calls = []

    async def job():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        if len(calls) == 3:
            raise Stop
        return 0

    with pytest.raises(Stop):
        await run_periodically("test-job", job, 0)

    text = metrics.render().decode()
    assert 'diddi_jobs_total{job_type="test-job",outcome="error"} 1.0' in text
    assert 'diddi_jobs_total{job_type="test-job",outcome="success"} 1.0' in text
    assert 'diddi_worker_heartbeat_timestamp_seconds{worker_type="test-job"}' in text


def test_the_rewards_fact_queue_shows_what_waits_and_what_was_refused(client):
    store = app.state.reward_fact_store
    store.records.clear()
    store.records["a"] = RewardFactRecord("a", {})
    store.records["b"] = RewardFactRecord("b", {}, status="failed")
    text = _scrape(client)
    store.records.clear()
    assert 'diddi_queue_pending{queue="rewards_facts"} 1.0' in text
    assert 'diddi_queue_dead_letter{queue="rewards_facts"} 1.0' in text
    assert 'diddi_queue_oldest_age_seconds{queue="rewards_facts"}' in text


@pytest.mark.asyncio
async def test_the_database_store_reports_the_same_queue_state(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'facts.db').as_posix()}")
    async with engine.begin() as connection:
        await connection.run_sync(RewardFactModel.__table__.create)
    store = SqlRewardFactStore(async_sessionmaker(engine))
    try:
        assert await store.queue_state() == (0, 0, None)
        await store.add(RewardFactRecord("a", {}))
        await store.add(RewardFactRecord("b", {}))
        await store.mark_failed("b", "HTTP 422", 1)
        pending, failed, oldest = await store.queue_state()
    finally:
        await engine.dispose()
    assert (pending, failed) == (1, 1) and oldest is not None
