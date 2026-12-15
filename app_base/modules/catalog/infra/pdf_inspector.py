"""Read a seller's PDF with PDFium, in a separate process: the file is untrusted and PDFium is not thread-safe."""

import asyncio
import logging
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw

logger = logging.getLogger("diddi_shop.pdf")

TIMEOUT_SECONDS = 30


def _page_count(content: bytes) -> int | None:
    try:
        document = pdfium.PdfDocument(content)
    except pdfium.PdfiumError:
        return None
    try:
        if pdfium_raw.FPDF_GetSecurityHandlerRevision(document.raw) != -1:
            return None  # encrypted or restricted
        return len(document) or None
    finally:
        document.close()


class PdfiumInspector:
    def __init__(self) -> None:
        self._pool: ProcessPoolExecutor | None = None

    async def page_count(self, content: bytes) -> int | None:
        # "spawn": forking a process that already runs threads can deadlock the child.
        self._pool = self._pool or ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"))
        loop = asyncio.get_running_loop()
        try:
            return await asyncio.wait_for(loop.run_in_executor(self._pool, _page_count, content), TIMEOUT_SECONDS)
        except (BrokenProcessPool, TimeoutError):
            logger.exception("PDF inspection failed")
            self._drop()
            return None

    def _drop(self) -> None:
        pool, self._pool = self._pool, None
        if pool is not None:
            for process in list((pool._processes or {}).values()):
                process.terminate()  # a hung parser must not block the next document
            pool.shutdown(wait=False, cancel_futures=True)
