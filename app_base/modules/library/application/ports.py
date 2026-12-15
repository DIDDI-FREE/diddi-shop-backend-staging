from pathlib import Path
from typing import Protocol

from app_base.modules.library.domain.entities import Entitlement


class DocumentStore(Protocol):
    async def path_for(self, entitlement: Entitlement) -> Path:
        """A local copy of the purchased PDF, checked against the hash frozen at purchase."""
        ...


class PageRenderer(Protocol):
    async def render(self, path: Path, page_index: int, watermark: list[str]) -> bytes:
        """One page as an image carrying the watermark. The PDF itself is never returned."""
        ...
