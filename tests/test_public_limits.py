"""V2: photo addresses are asked once, and the open routes have a safety net per visitor."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app_base.core.client_ip import client_ip
from app_base.core.rate_limit import SlidingWindowLimiter
from app_base.main import app
from app_base.modules.catalog.application.use_cases import CatalogService
from app_base.modules.catalog.domain.entities import Product, ProductStatus
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.shops.infra.repositories import InMemoryShopRepository


class Files:
    def __init__(self, broken=()):
        self.calls, self.broken, self.running, self.peak = [], set(broken), 0, 0

    async def public_or_signed_url(self, file_id):
        self.calls.append(file_id)
        self.running += 1
        self.peak = max(self.peak, self.running)
        await asyncio.sleep(0.01)
        self.running -= 1
        if file_id in self.broken:
            raise RuntimeError("DiddiFiles unavailable")
        return f"https://files.test/{file_id}"


def _products(count, photos=2):
    return [Product(f"p{i}", "s1", "T", "", 100, "XOF", 1, "x", [f"f{i}-{j}" for j in range(photos)],
                    ProductStatus.PUBLISHED) for i in range(count)]


@pytest.mark.asyncio
async def test_every_photo_address_is_asked_once_and_a_few_at_a_time():
    files = Files()
    catalog = CatalogService(InMemoryProductRepository(), InMemoryShopRepository(), files)
    products = _products(30)
    first = await catalog.photo_entries(products)
    again = await catalog.photo_entries(products)
    assert len(files.calls) == 60 and len(set(files.calls)) == 60  # a page of 30 products, asked once
    assert files.peak <= 8
    assert first == again and first["p3"][1] == ("f3-1", "https://files.test/f3-1")


@pytest.mark.asyncio
async def test_a_photo_that_cannot_be_read_is_left_out_not_the_whole_page():
    catalog = CatalogService(InMemoryProductRepository(), InMemoryShopRepository(), Files(broken={"f1-0"}))
    entries = await catalog.photo_entries(_products(3))
    assert [url for _f, url in entries["p1"]] == ["https://files.test/f1-1"]
    assert len(entries["p0"]) == 2 and len(entries["p2"]) == 2


def test_the_limiter_counts_per_key_and_forgets_after_the_window():
    now = [0.0]
    limiter = SlidingWindowLimiter(2, clock=lambda: now[0])
    assert limiter.allow("a") and limiter.allow("a") and not limiter.allow("a") and limiter.allow("b")
    now[0] = 61
    assert limiter.allow("a")


def test_idle_keys_do_not_pile_up():
    now = [0.0]
    limiter = SlidingWindowLimiter(1, clock=lambda: now[0])
    limiter.MAX_KEYS = 10
    for i in range(30):
        limiter.allow(f"k{i}")
    now[0] = 100
    limiter.allow("fresh")
    assert len(limiter._hits) < 30


def _request(peer, headers):
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers=headers)


def test_the_visitor_address_comes_from_the_proxy_only_when_the_request_really_comes_from_it():
    assert client_ip(_request("172.18.0.3", {"x-real-ip": "41.202.10.5"})) == "41.202.10.5"
    # someone reaching the API directly cannot pick the address that is counted
    assert client_ip(_request("41.202.10.5", {"x-real-ip": "1.2.3.4"})) == "41.202.10.5"
    assert client_ip(_request("172.18.0.3", {"x-real-ip": "not-an-ip"})) == "172.18.0.3"
    assert client_ip(_request("172.18.0.3", {})) == "172.18.0.3"
    assert client_ip(SimpleNamespace(client=None, headers={})) == "unknown"


def test_a_visitor_who_reads_too_fast_is_slowed_down_and_the_others_are_not():
    with TestClient(app) as client:
        app.state.public_limiter = SlidingWindowLimiter(3)
        codes = [client.get("/v1/catalog/products", headers={"X-Actor-Id": "reader-1"}).status_code for _ in range(5)]
        assert codes == [200, 200, 200, 429, 429]
        slow = client.get("/v1/catalog/products", headers={"X-Actor-Id": "reader-1"})
        assert slow.headers["retry-after"] == "60" and slow.json()["error"] == "RATE_LIMITED"
        assert client.get("/v1/catalog/products", headers={"X-Actor-Id": "reader-2"}).status_code == 200
        assert client.get("/health").status_code == 200  # probes are never limited
