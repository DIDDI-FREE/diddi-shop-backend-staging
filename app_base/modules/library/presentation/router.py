from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from app_base.core.auth_deps import Actor, current_actor
from app_base.modules.library.application.reader import ReaderService

router = APIRouter(tags=["library"])

_OPERATORS = {"admin", "support", "service"}


class LibraryItemResponse(BaseModel):
    id: str
    product_id: str
    title: str
    page_count: int


class LibraryListResponse(BaseModel):
    items: list[LibraryItemResponse]


def reader_service(request: Request) -> ReaderService:
    return request.app.state.reader_service


@router.get("/v1/me/library", response_model=LibraryListResponse)
async def my_library(actor: Actor = Depends(current_actor), service: ReaderService = Depends(reader_service)):
    return {"items": await service.library(actor.subject)}


@router.get("/v1/library/{entitlement_id}", response_model=LibraryItemResponse)
async def library_item(
    entitlement_id: str, actor: Actor = Depends(current_actor), service: ReaderService = Depends(reader_service)
):
    return await service.describe(entitlement_id, actor.subject, privileged=actor.actor_type in _OPERATORS)


@router.get(
    "/v1/library/{entitlement_id}/pages/{page_number}",
    response_class=Response,
    responses={200: {"content": {"image/webp": {}}, "description": "One page, watermarked. Never the PDF."}},
)
async def library_page(
    entitlement_id: str,
    page_number: int,
    actor: Actor = Depends(current_actor),
    service: ReaderService = Depends(reader_service),
):
    image = await service.page(
        entitlement_id, page_number, actor.subject, privileged=actor.actor_type in _OPERATORS
    )
    return Response(
        image,
        media_type="image/webp",
        headers={
            "Cache-Control": "no-store, private",
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
        },
    )
