"""Health and readiness endpoints (§12.4.1, §12.4.2, §12.11)."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from deckgen.db import get_async_session
from deckgen.redis_client import get_redis

router = APIRouter()


@router.get("/health", status_code=200)
async def health() -> dict[str, str]:
    """Liveness probe — process is alive."""
    return {"status": "ok"}


@router.get("/ready", response_model=None)
async def ready(
    db: Annotated[AsyncSession, Depends(get_async_session)],
) -> dict[str, str] | JSONResponse:
    """Readiness probe — DB and Redis are reachable."""
    try:
        await db.execute(text("SELECT 1"))
        redis = get_redis()
        await redis.ping()
        return {"status": "ready"}
    except Exception as e:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "reason": str(e)},
        )
