"""Ticket 616: a reader who asks for many pages at once gets 429, never 500, and does not stall the others."""

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from app_base.core.console_logging import configure_console_logging
from app_base.core.errors import RateLimitedError
from app_base.modules.library.application.reader import MAX_PAGES_AT_ONCE
from app_base.modules.library.infra import page_renderer
from app_base.modules.library.infra.page_renderer import PdfiumPageRenderer
from tests.test_digital_reader import _reader


class SlowRenderer:
    """Holds every page until the test lets go, to keep many requests in flight."""

    def __init__(self):
        self.gate = asyncio.Event()
        self.started = 0

    async def render(self, path, page_index, watermark):
        self.started += 1
        await self.gate.wait()
        return b"image"


@pytest.mark.asyncio
async def test_one_reader_asking_for_many_pages_at_once_gets_429_for_the_extra_ones_and_can_read_again_after(tmp_path):
    service, _renderer, _ = await _reader(tmp_path)
    slow = service.renderer = SlowRenderer()
    pending = [asyncio.create_task(service.page("e1", 1, "buyer")) for _ in range(MAX_PAGES_AT_ONCE)]
    await asyncio.sleep(0.05)
    assert slow.started == MAX_PAGES_AT_ONCE
    with pytest.raises(RateLimitedError):
        await service.page("e1", 2, "buyer")  # the 4th at once
    slow.gate.set()
    assert [len(await task) for task in pending] == [5, 5, 5]
    assert await service.page("e1", 3, "buyer") == b"image"  # what was in flight is released


@pytest.mark.asyncio
async def test_a_page_that_fails_still_frees_the_place_of_the_reader(tmp_path):
    service, _renderer, _ = await _reader(tmp_path)

    class Broken:
        async def render(self, *_):
            raise RuntimeError("renderer down")

    service.renderer = Broken()
    for _ in range(MAX_PAGES_AT_ONCE * 2):
        with pytest.raises(RuntimeError):
            await service.page("e1", 1, "buyer")  # never "wait for the pages already requested"


@pytest.mark.asyncio
async def test_the_queue_for_the_worker_is_bounded_and_refuses_at_once(monkeypatch):
    renderer = PdfiumPageRenderer(max_waiting=2)
    gate = asyncio.Event()

    async def slow_draw(*_):
        await gate.wait()
        return b"image"

    monkeypatch.setattr(renderer, "_draw", slow_draw)
    running = [asyncio.create_task(renderer.render("p", 0, [])) for _ in range(3)]  # 1 drawing + 2 waiting
    await asyncio.sleep(0.05)
    with pytest.raises(RateLimitedError):
        await renderer.render("p", 0, [])
    gate.set()
    assert await asyncio.gather(*running) == [b"image"] * 3


@pytest.mark.asyncio
async def test_waiting_for_the_worker_is_not_counted_as_drawing_time(monkeypatch):
    """The timeout of ticket 616: with a long queue the last page waited more than 30 s, timed out, and stopping the
    worker broke every page behind it."""
    monkeypatch.setattr(page_renderer, "TIMEOUT_SECONDS", 0.2)
    renderer = PdfiumPageRenderer(max_waiting=8)
    dropped = []
    monkeypatch.setattr(renderer, "_drop", lambda: dropped.append(True))

    monkeypatch.setattr(page_renderer, "_render", lambda *_: time.sleep(0.15) or b"image")  # 0.15 s per page
    renderer._pool = ThreadPoolExecutor(max_workers=1)  # the same single worker, without a second process
    results = await asyncio.gather(*(renderer.render("p", 0, []) for _ in range(4)))  # the 4th waits 0.45 s in all
    assert results == [b"image"] * 4 and not dropped


def test_an_unexpected_error_leaves_a_traceback_on_the_container_output_even_with_telemetry_handlers(capsys):
    logger = logging.getLogger("diddi_shop")
    logger.addHandler(logging.NullHandler())  # what the telemetry export does: the logger now has a handler
    configure_console_logging()
    configure_console_logging()  # twice: still one line per error
    try:
        raise ValueError("pool exhausted")
    except ValueError:
        logging.getLogger("diddi_shop.api").exception("Unhandled error")
    err = capsys.readouterr().err
    assert err.count("Unhandled error") == 1 and "Traceback" in err and "pool exhausted" in err
