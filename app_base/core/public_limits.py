from fastapi import Depends, HTTPException, Request

from app_base.core.auth_deps import Actor, optional_actor
from app_base.core.client_ip import client_ip


async def public_rate_limit(request: Request, actor: Actor | None = Depends(optional_actor)) -> None:
    """A safety net on the open, costly routes: a script reading everything, not a person browsing.

    Signed-in callers are counted by account, visitors by address (many people can share one mobile address,
    so the limit is generous)."""
    limiter = getattr(request.app.state, "public_limiter", None)
    if limiter is None:
        return  # a missing safety net must never take the catalogue down
    key = f"user:{actor.subject}" if actor is not None else f"ip:{client_ip(request)}"
    if not limiter.allow(key):
        raise HTTPException(status_code=429, detail="too many requests, slow down", headers={"Retry-After": "60"})
