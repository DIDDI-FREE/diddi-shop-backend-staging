from typing import Protocol


class ProductFilePort(Protocol):
    async def confirm_upload(self, file_id: str) -> dict: ...

    async def metadata(self, file_id: str) -> dict: ...

    async def public_or_signed_url(self, file_id: str) -> str: ...


class DocumentFilePort(Protocol):
    async def create_upload_session(self, payload: dict) -> dict: ...

    async def confirm_upload(self, file_id: str) -> dict: ...

    async def metadata(self, file_id: str) -> dict: ...

    async def download(self, file_id: str, max_bytes: int) -> bytes:
        """The file's bytes, stopping after ``max_bytes + 1``."""
        ...


class DocumentInspector(Protocol):
    async def page_count(self, content: bytes) -> int | None:
        """Pages of a readable, unprotected PDF; ``None`` for anything else."""
        ...
