from collections.abc import Callable

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.routing import APIRoute

from app_base.core.auth_deps import Actor, optional_actor
from app_base.core.client_ip import client_ip
from app_base.modules.analytics.application.collector import EventCollector
from app_base.modules.analytics.presentation.schemas import UsageEventBatch, UsageEventReceipt

MAX_BODY_BYTES = 64 * 1024


class SmallBodyRoute(APIRoute):
    """Refuse a large body before it is read: a dependency would run after the body was already parsed."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def checked(request: Request) -> Response:
            length = request.headers.get("content-length", "")
            if length.isdigit() and int(length) > MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail="the batch is larger than 64 KB")
            return await handler(request)

        return checked


router = APIRouter(tags=["analytics"], route_class=SmallBodyRoute)


def event_collector(request: Request) -> EventCollector:
    return request.app.state.event_collector


async def best_effort_actor(
    request: Request, authorization: str | None = Header(default=None), x_actor_id: str | None = Header(default=None)
) -> Actor | None:
    """Who sends the events, if a valid token comes with them. A missing or expired token never loses events."""
    try:
        return await optional_actor(request, authorization, x_actor_id)
    except HTTPException:
        return None


async def events_rate_limit(request: Request, actor: Actor | None = Depends(best_effort_actor)) -> None:
    limiter = getattr(request.app.state, "events_limiter", None)
    if limiter is None:
        return
    key = f"user:{actor.subject}" if actor is not None else f"ip:{client_ip(request)}"
    if not limiter.allow(key):
        raise HTTPException(status_code=429, detail="too many event batches, send fewer and larger ones",
                            headers={"Retry-After": "60"})


@router.post(
    "/v1/events",
    status_code=202,
    response_model=UsageEventReceipt,
    dependencies=[Depends(events_rate_limit)],
)
async def report_events(
    body: UsageEventBatch,
    actor: Actor | None = Depends(best_effort_actor),
    collector: EventCollector = Depends(event_collector),
):
    """What the app saw, with or without an account: 50 events and 64 KB at most. Never an error for a stale event."""
    accepted, ignored = await collector.collect(
        {"anonymous_id": body.anonymous_id, "session_id": body.session_id, "context": body.context.model_dump()},
        [event.model_dump() for event in body.events],
        user_id=actor.subject if actor is not None else None,
    )
    return {"accepted": accepted, "ignored": ignored}
