"""Auth routes: /api/auth/* and /api/me (§12.4.3–12.4.6)."""

import asyncio
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deckgen.auth import magic_link, session as session_store
from deckgen.auth.dependencies import current_user, require_client_header
from deckgen.config import settings
from deckgen.db import get_async_session
from deckgen.middleware.rate_limit import require_login_rate_limit, require_verify_rate_limit
from deckgen.models.game import Game
from deckgen.models.user import User
from deckgen.schemas.api import (
    GameSummary,
    LoginRequest,
    MeResponse,
    VerifyRequest,
)
from deckgen.schemas.game import GameStatus

router = APIRouter()

_COOKIE_NAME = settings.session_cookie_name
_SESSION_MAX_AGE = 60 * 60 * 24 * 30  # 30 days


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _set_session_cookie(response: Response, sid: str, ttl_days: int = 30) -> None:
    response.set_cookie(
        key=_COOKIE_NAME,
        value=sid,
        max_age=ttl_days * 86400,
        httponly=True,
        secure=True,
        samesite="none",
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.set_cookie(
        key=_COOKIE_NAME,
        value="",
        max_age=0,
        httponly=True,
        secure=True,
        samesite="none",
        path="/",
    )


async def _build_me_response(db: AsyncSession, user: User) -> MeResponse:
    result = await db.execute(
        select(Game)
        .where(Game.owner_user_id == user.id)
        .where(
            Game.status.in_([
                GameStatus.GENERATING.value,
                GameStatus.READY.value,
                GameStatus.ACTIVE.value,
            ])
        )
        .order_by(Game.updated_at.desc())
        .limit(20)
    )
    games = result.scalars().all()
    return MeResponse(
        user_id=user.id,
        email=user.email,
        is_guest=user.is_guest,
        active_games=[
            GameSummary(
                id=g.id,
                theme_summary=g.theme_summary,
                status=GameStatus(g.status),
                current_player_index=g.current_player_index,
                turn_number=g.turn_number,
                updated_at=g.updated_at,
            )
            for g in games
        ],
    )


async def _pad_response_time(start: float, floor_ms: float = 200.0) -> None:
    """Pad response to a constant floor to prevent timing-based enumeration."""
    elapsed_ms = (time.monotonic() - start) * 1000
    remaining = floor_ms - elapsed_ms
    if remaining > 0:
        await asyncio.sleep(remaining / 1000)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("/api/auth/login", status_code=202)
async def login(
    req: LoginRequest,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_async_session)],
    _rl: Annotated[None, Depends(require_login_rate_limit)],
) -> Response:
    start = time.monotonic()
    await magic_link.issue_magic_link(
        db,
        email=str(req.email),
        ip=(request.client.host if request.client else ""),
        user_agent=request.headers.get("user-agent", ""),
    )
    await _pad_response_time(start, floor_ms=200)
    return Response(status_code=202)


@router.post("/api/auth/verify")
async def verify(
    req: VerifyRequest,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_async_session)],
    _rl: Annotated[None, Depends(require_verify_rate_limit)],
) -> MeResponse:
    ip = (request.client.host if request.client else "")
    user = await magic_link.verify_magic_link(db, token=req.token, ip=ip)
    sid = await session_store.create_session(
        user_id=user.id,
        kind="authenticated",
        ip=ip,
        user_agent=request.headers.get("user-agent", ""),
    )
    _set_session_cookie(response, sid, ttl_days=30)
    return await _build_me_response(db, user)


@router.post("/api/auth/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    _csrf: Annotated[None, Depends(require_client_header)],
) -> Response:
    session = getattr(request.state, "session", None)
    if session is not None:
        sid = request.cookies.get(_COOKIE_NAME, "")
        if sid:
            await session_store.delete_session(sid, session.user_id)
    _clear_session_cookie(response)
    return Response(status_code=204)


@router.get("/api/me")
async def me(
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_async_session)],
) -> MeResponse:
    return await _build_me_response(db, user)
