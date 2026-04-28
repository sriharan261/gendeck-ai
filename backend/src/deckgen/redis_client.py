from redis.asyncio import Redis, from_url

from deckgen.config import settings

# Module-level singleton — initialised once, reused across requests.
# Replaced with a test double in conftest.py.
_redis: Redis | None = None


def get_redis() -> Redis:
    """Return the shared async Redis client, creating it on first call."""
    global _redis
    if _redis is None:
        _redis = from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
        )
    return _redis


async def close_redis() -> None:
    """Graceful shutdown — call from FastAPI lifespan."""
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None
