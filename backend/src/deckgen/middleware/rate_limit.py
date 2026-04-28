"""Route-level rate-limit dependencies (§8.12, §12.7).

Rate limiting is a FastAPI Depends, not a middleware — only some routes
are limited, each with their own bucket. Four dependencies:

  require_login_rate_limit    — 20/IP/day, 5/email/hour (login bucket)
  require_verify_rate_limit   — 50/IP/hour, 10/token/hour (verify bucket)
  require_deck_gen_rate_limit — 10/user/day (deck-gen bucket)
  require_narrative_rate_limit — 500/user/day (narrative bucket)
"""

from datetime import datetime, timezone
from typing import Annotated

import hashlib

from fastapi import Depends, HTTPException, Request

from deckgen.auth.dependencies import current_user
from deckgen.config import settings
from deckgen.models.user import User
from deckgen.redis_client import get_redis


def _sha256_prefix(value: str, length: int = 16) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:length]


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _hour() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")


async def _incr_with_ttl(key: str, ttl: int, limit: int) -> int:
    """Increment Redis counter. Sets TTL on first increment. Returns count."""
    redis = get_redis()
    count = await redis.incr(key)
    if count == 1:
        await redis.expire(key, ttl)
    return count


# ---------------------------------------------------------------------------
# Login rate limit — applied to POST /api/auth/login
# ---------------------------------------------------------------------------

async def require_login_rate_limit(request: Request) -> None:
    """20/IP/day, 5/email/hour for the login endpoint.
    IP check only — email is in the body which we can't read here without
    consuming the stream. The per-email check is also done inside magic_link.py."""
    ip = (request.client.host if request.client else "") or ""
    ip_hash = _sha256_prefix(ip) if ip else "unknown"

    ip_key = f"rl:login:ip:{ip_hash}:{_today()}"
    ip_count = await _incr_with_ttl(ip_key, ttl=86400, limit=20)
    if ip_count > 20:
        raise HTTPException(
            status_code=429,
            detail={"error_code": "rate_limited", "message": "Too many login attempts.", "retry_after": 3600},
        )


# ---------------------------------------------------------------------------
# Verify rate limit — applied to POST /api/auth/verify
# ---------------------------------------------------------------------------

async def require_verify_rate_limit(request: Request) -> None:
    """50/IP/hour for the verify endpoint. Per-token check is done in magic_link.py."""
    ip = (request.client.host if request.client else "") or ""
    ip_hash = _sha256_prefix(ip) if ip else "unknown"

    ip_key = f"rl:verify:ip:{ip_hash}:{_hour()}"
    ip_count = await _incr_with_ttl(ip_key, ttl=3600, limit=50)
    if ip_count > 50:
        raise HTTPException(
            status_code=429,
            detail={"error_code": "rate_limited", "message": "Too many verify attempts.", "retry_after": 3600},
        )


# ---------------------------------------------------------------------------
# Deck-gen rate limit — applied to POST /api/games
# ---------------------------------------------------------------------------

async def require_deck_gen_rate_limit(
    user: Annotated[User, Depends(current_user)],
) -> None:
    """10 deck generations per user per day (configurable via settings)."""
    key = f"rl:deckgen:user:{user.id}:{_today()}"
    count = await _incr_with_ttl(key, ttl=86400, limit=settings.rl_decks_per_user_per_day)
    if count > settings.rl_decks_per_user_per_day:
        raise HTTPException(
            status_code=429,
            detail={
                "error_code": "rate_limited",
                "message": "Daily deck generation limit reached. Try again tomorrow.",
                "retry_after": _seconds_until_midnight_utc(),
            },
        )


# ---------------------------------------------------------------------------
# Narrative rate limit — applied to POST /api/games/{id}/end-turn
# ---------------------------------------------------------------------------

async def require_narrative_rate_limit(
    user: Annotated[User, Depends(current_user)],
) -> None:
    """500 narrative turns per user per day (configurable via settings)."""
    key = f"rl:narrative:user:{user.id}:{_today()}"
    count = await _incr_with_ttl(key, ttl=86400, limit=settings.rl_narratives_per_user_per_day)
    if count > settings.rl_narratives_per_user_per_day:
        raise HTTPException(
            status_code=429,
            detail={
                "error_code": "rate_limited",
                "message": "Daily turn limit reached. Try again tomorrow.",
                "retry_after": _seconds_until_midnight_utc(),
            },
        )


def _seconds_until_midnight_utc() -> int:
    now = datetime.now(timezone.utc)
    from datetime import timedelta
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((midnight - now).total_seconds())
