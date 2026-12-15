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

logger = logging.getLogger("diddi_shop.pdf")

TIMEOUT_SECONDS = 30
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
    def __init__(self, max_side_px: int = 1800) -> None:
        self.max_side_px = max_side_px
        self._pool: ProcessPoolExecutor | None = None

    async def render(self, path: Path, page_index: int, watermark: list[str]) -> bytes:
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
