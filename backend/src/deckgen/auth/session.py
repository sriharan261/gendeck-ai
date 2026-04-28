"""Redis-backed session store.

Session data shape (§8.5):
  user_id, kind, created_at, last_seen_at, ip_hash, user_agent

TTLs:
  authenticated — 30 days sliding
  guest         — 90 days sliding
"""

import hashlib
import secrets
from datetime import datetime, timezone
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel

from deckgen.redis_client import get_redis

SESSION_TTL_AUTHED: int = 60 * 60 * 24 * 30   # 30 days
SESSION_TTL_GUEST: int  = 60 * 60 * 24 * 90   # 90 days


class SessionData(BaseModel):
    user_id: UUID
    kind: Literal["authenticated", "guest"]
    created_at: datetime
    last_seen_at: datetime
    ip_hash: str
    user_agent: str


def _ttl_for_kind(kind: str) -> int:
    return SESSION_TTL_AUTHED if kind == "authenticated" else SESSION_TTL_GUEST


def _session_key(sid: str) -> str:
    return f"session:{sid}"


def _user_sessions_key(user_id: UUID) -> str:
    return f"user_sessions:{user_id}"


async def create_session(
    user_id: UUID,
    kind: Literal["authenticated", "guest"],
    ip: str = "",
    user_agent: str = "",
) -> str:
    """Create a Redis session. Returns the new sid."""
    sid = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    ip_hash = hashlib.sha256(ip.encode()).hexdigest() if ip else ""
    data = SessionData(
        user_id=user_id,
        kind=kind,
        created_at=now,
        last_seen_at=now,
        ip_hash=ip_hash,
        user_agent=user_agent[:200],
    )
    redis = get_redis()
    ttl = _ttl_for_kind(kind)
    await redis.set(_session_key(sid), data.model_dump_json(), ex=ttl)
    await redis.sadd(_user_sessions_key(user_id), sid)
    return sid


async def load_session(sid: str) -> Optional[SessionData]:
    """Load session from Redis. Returns None if missing or expired."""
    redis = get_redis()
    raw = await redis.get(_session_key(sid))
    if raw is None:
        return None
    return SessionData.model_validate_json(raw)


async def refresh_session(sid: str, kind: str) -> None:
    """Slide the TTL — called on every authenticated/guest request."""
    redis = get_redis()
    await redis.expire(_session_key(sid), _ttl_for_kind(kind))


async def delete_session(sid: str, user_id: UUID) -> None:
    """Delete a session (logout or revocation). Removes from user's set too."""
    redis = get_redis()
    await redis.delete(_session_key(sid))
    await redis.srem(_user_sessions_key(user_id), sid)
