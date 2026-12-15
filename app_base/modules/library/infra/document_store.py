"""A disk copy of each purchased PDF, so a page turn does not download the file again."""

import asyncio
import os
from hashlib import sha256
from pathlib import Path

from app_base.core.errors import ConflictError
from app_base.modules.catalog.domain.entities import MAX_DOCUMENT_BYTES
from app_base.modules.library.domain.entities import Entitlement


class DiskDocumentStore:
    def __init__(self, directory: str | Path, files) -> None:
        self.directory = Path(directory)
        self.files = files
        self._locks: dict[str, asyncio.Lock] = {}

    async def path_for(self, entitlement: Entitlement) -> Path:
        path = self.directory / f"{entitlement.document_sha256}.pdf"
        if path.exists():
            return path
        lock = self._locks.setdefault(entitlement.document_sha256, asyncio.Lock())
        async with lock:
            if path.exists():
                return path
            content = await self.files.download(entitlement.document_file_id, MAX_DOCUMENT_BYTES)
            if sha256(content).hexdigest() != entitlement.document_sha256:
                raise ConflictError("the stored document is not the one that was sold")
            await asyncio.to_thread(self._write, path, content)
        return path

    @staticmethod
    def _write(path: Path, content: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_bytes(content)
        os.replace(temporary, path)  # a reader never sees a half-written file
