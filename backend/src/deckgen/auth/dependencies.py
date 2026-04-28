"""FastAPI dependencies for auth and session resolution.

Four dependencies (§8.10) + CSRF check (§8.8).
"""

from typing import Annotated, Optional, TYPE_CHECKING

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from deckgen.auth.session import SessionData
from deckgen.db import get_async_session
from deckgen.models.user import User

if TYPE_CHECKING:
    pass


async def require_client_header(
    x_deckgen_client: Annotated[str | None, Header()] = None,
) -> None:
    """Reject requests missing the custom CSRF header (§8.8).

    All mutating routes depend on this. Browser-initiated cross-origin
    requests cannot set arbitrary headers, so forged CSRF requests from
    third-party origins are blocked even with a valid cookie.
    """
    if x_deckgen_client != "1":
        raise HTTPException(
            status_code=400,
            detail="Missing or invalid X-Deckgen-Client header.",
        )


async def current_session(request: Request) -> Optional[SessionData]:
    """Returns the session if present — may be guest, authenticated, or None.
    Populated by the guest-session middleware; use this only in cases where
    unauthenticated access is explicitly allowed."""
    return getattr(request.state, "session", None)


async def current_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_async_session)],
) -> User:
    """Returns the current User row, guest or authenticated. Middleware has
    already ensured at least a guest session exists for non-public routes."""
    session: Optional[SessionData] = getattr(request.state, "session", None)
    if session is None:
        raise HTTPException(status_code=401, detail="No active session.")
    user = await db.get(User, session.user_id)
    if user is None or user.deleted_at is not None:
        raise HTTPException(status_code=401, detail="Session invalid.")
    return user


async def require_authenticated_user(
    user: Annotated[User, Depends(current_user)],
) -> User:
    """Use for routes that require an email-verified account. Rejects guests."""
    if user.is_guest:
        raise HTTPException(
            status_code=403,
            detail="This action requires an authenticated account.",
        )
    return user


async def require_admin(
    user: Annotated[User, Depends(require_authenticated_user)],
) -> User:
    """Use for admin-only routes. v1 has none; this is a v2 seam."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required.")
    return user
