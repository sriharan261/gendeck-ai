"""SSE deck-stream endpoint (§12.10).

GET /api/games/{game_id}/deck-stream

Streams Redis XREAD events to the client as Server-Sent Events.
Supports Last-Event-ID reconnection. Keepalive comments every 10s.
Times out after 5 minutes of idle.
"""

import asyncio
import json
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Header
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from deckgen.auth.dependencies import current_user
from deckgen.db import get_async_session
from deckgen.models.game import Game
from deckgen.models.user import User
from deckgen.redis_client import get_redis

router = APIRouter()
logger = structlog.get_logger()

_KEEPALIVE_INTERVAL_S = 10
_MAX_IDLE_S = 300  # 5 minutes


@router.get("/api/games/{game_id}/deck-stream")
async def deck_stream(
    game_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_async_session)],
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    # Ownership gate — check before opening the stream
    game = await db.get(Game, game_id)
    if game is None or game.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="game_not_found")

    stream_key = f"stream:{game_id}"
    # Resume from Last-Event-ID or from the beginning
    start_id = last_event_id if last_event_id else "0"

    return StreamingResponse(
        _event_generator(stream_key, start_id, str(game_id)),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        },
    )


async def _event_generator(stream_key: str, start_id: str, game_id: str):
    """Yield SSE-formatted strings from the Redis stream."""
    redis = get_redis()
    cursor = start_id
    idle_seconds = 0

    try:
        while idle_seconds < _MAX_IDLE_S:
            # XREAD with 1-second block timeout
            results = await redis.xread(
                {stream_key: cursor},
                block=1000,  # ms
                count=50,
            )
            if results:
                idle_seconds = 0
                _stream_key_bytes, entries = results[0]
                for entry_id, fields in entries:
                    cursor = entry_id
                    event = fields.get("event", "message")
                    data = fields.get("data", "{}")
                    yield f"id: {entry_id}\nevent: {event}\ndata: {data}\n\n"
                    # Stop after terminal events
                    if event in ("done", "error"):
                        return
            else:
                idle_seconds += 1
                # Emit keepalive SSE comment
                if idle_seconds % _KEEPALIVE_INTERVAL_S == 0:
                    yield ": keepalive\n\n"
    except asyncio.CancelledError:
        # Client disconnected — normal
        pass
    except Exception:
        logger.exception("stream.error", game_id=game_id)
        error_payload = json.dumps({"error_code": "internal_error", "message": "Stream error."})
        yield f"event: error\ndata: {error_payload}\n\n"
