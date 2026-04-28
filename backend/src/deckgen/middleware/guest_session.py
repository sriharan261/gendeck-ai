"""Guest-session auto-creation middleware (§8.7).

Runs after request_id and logging, before route handlers.

Behaviour:
  - Skipped for routes in _SKIP_PATHS and OPTIONS requests.
  - Reads the session cookie. If valid: attaches SessionData to request.state.session.
  - If missing or invalid: creates a new guest user row + Redis session, sets cookie.
  - On response exit: slides the session TTL (sliding-window expiry).
"""

import structlog
from starlette.requests import Request
from starlette.responses import Response

from deckgen.auth import session as session_store
from deckgen.config import settings
from deckgen.db import AsyncSessionLocal
from deckgen.models.user import User
from deckgen.schemas.ids import uuid_v7

logger = structlog.get_logger()

# Routes where no guest session is created or checked
_SKIP_PREFIXES = ("/health", "/ready", "/api/auth/")
_SKIP_METHODS = ("OPTIONS",)

# Cookie name
_COOKIE_NAME = settings.session_cookie_name


def _should_skip(request: Request) -> bool:
    if request.method in _SKIP_METHODS:
        return True
    path = request.url.path
    return any(path.startswith(prefix) for prefix in _SKIP_PREFIXES)


async def guest_session_middleware(request: Request, call_next) -> Response:
    if _should_skip(request):
        request.state.session = None
        response = await call_next(request)
        return response

    sid = request.cookies.get(_COOKIE_NAME)
    session = None
    new_sid: str | None = None

    if sid:
        session = await session_store.load_session(sid)

    if session is None:
        # Issue a new guest identity
        new_sid = await _create_guest_session(request)
        if new_sid:
            session = await session_store.load_session(new_sid)

    request.state.session = session

    response = await call_next(request)

    if new_sid:
        # Set cookie for the new guest session
        _set_cookie(response, new_sid, session_store.SESSION_TTL_GUEST)
    elif sid and session is not None:
        # Slide the existing session TTL
        await session_store.refresh_session(sid, session.kind)

    return response


async def _create_guest_session(request: Request) -> str | None:
    """Insert a guest user row and create a Redis session. Returns new sid."""
    ip = (request.client.host if request.client else "") or ""
    ua = request.headers.get("user-agent", "")
    try:
        async with AsyncSessionLocal() as db:
            async with db.begin():
                user = User(
                    id=uuid_v7(),
                    email=None,
                    is_guest=True,
                    is_admin=False,
                    display_name=None,
                )
                db.add(user)
        # Session must be created after DB commit so the user row exists
        sid = await session_store.create_session(
            user_id=user.id,
            kind="guest",
            ip=ip,
            user_agent=ua,
        )
        return sid
    except Exception:
        logger.exception("guest_session.create_failed")
        return None


def _set_cookie(response: Response, sid: str, max_age: int) -> None:
    response.set_cookie(
        key=_COOKIE_NAME,
        value=sid,
        max_age=max_age,
        httponly=True,
        secure=True,
        samesite="none",
        path="/",
    )
