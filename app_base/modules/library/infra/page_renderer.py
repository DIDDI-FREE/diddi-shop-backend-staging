"""Draw one page of a PDF as a watermarked image, in a separate process (untrusted file, PDFium not thread-safe)."""

import asyncio
import io
import logging
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFont

from app_base.core.errors import RateLimitedError

logger = logging.getLogger("diddi_shop.pdf")

TIMEOUT_SECONDS = 30  # for one page to be drawn, not for waiting its turn
MAX_WAITING = 8  # pages waiting for the single worker; more than that is refused at once
MAX_SCALE = 2.0


def _watermark(image: Image.Image, lines: list[str]) -> Image.Image:
    width, height = image.size
    font = ImageFont.load_default(size=max(14, width // 32))
    layer = Image.new("RGBA", (width * 2, height * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    text = "   ".join(lines)
    step = max(60, width // 5)
    across = int(draw.textlength(text, font=font)) + width // 8  # never overlap the next copy
    for row, y in enumerate(range(0, height * 2, step)):
        for x in range(-(across // 2) * (row % 2), width * 2, across):
            draw.text((x, y), text, font=font, fill=(90, 90, 90, 70))
    layer = layer.rotate(30, resample=Image.Resampling.BICUBIC)
    left, top = width // 2, height // 2
    layer = layer.crop((left, top, left + width, top + height))
    return Image.alpha_composite(image.convert("RGBA"), layer).convert("RGB")


def _render(path: str, page_index: int, lines: list[str], max_side: int) -> bytes:
    document = pdfium.PdfDocument(path)
    try:
        page = document[page_index]
        page_width, page_height = page.get_size()
        scale = min(MAX_SCALE, max_side / max(page_width, page_height, 1))
        image = page.render(scale=scale).to_pil()
        buffer = io.BytesIO()
        _watermark(image, lines).save(buffer, format="WEBP", quality=80)
        return buffer.getvalue()
    finally:
        document.close()


class PdfiumPageRenderer:
    def __init__(self, max_side_px: int = 1800, max_waiting: int = MAX_WAITING) -> None:
        self.max_side_px = max_side_px
        self.max_waiting = max_waiting
        self._pool: ProcessPoolExecutor | None = None
        self._turn = asyncio.Semaphore(1)  # one page at a time: the worker is a single process
        self._waiting = 0

    async def render(self, path: Path, page_index: int, watermark: list[str]) -> bytes:
        # Waiting for the worker must never be counted as drawing time: a long queue would time out the page
        # being drawn, and stopping the worker would break every page waiting behind it.
        if self._waiting >= self.max_waiting:
            raise RateLimitedError("the reader is busy, try again in a moment")
        self._waiting += 1
        try:
            await self._turn.acquire()
        finally:
            self._waiting -= 1
        try:
            return await self._draw(path, page_index, watermark)
        finally:
            self._turn.release()

    async def _draw(self, path: Path, page_index: int, watermark: list[str]) -> bytes:
        self._pool = self._pool or ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"))
        loop = asyncio.get_running_loop()
        call = loop.run_in_executor(self._pool, _render, str(path), page_index, watermark, self.max_side_px)
        try:
            return await asyncio.wait_for(call, TIMEOUT_SECONDS)
        except (BrokenProcessPool, TimeoutError):
            logger.exception("page rendering failed")
            self._drop()
            raise

    def _drop(self) -> None:
        pool, self._pool = self._pool, None
        if pool is not None:
            for process in list((pool._processes or {}).values()):
                process.terminate()
            pool.shutdown(wait=False, cancel_futures=True)
