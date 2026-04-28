"""Circuit breakers protecting the LLM call path.

Two breakers, both Redis-backed, both checked by check_breakers() at the
top of every LLM call in client.py.

Budget breaker — opens when daily spend >= DAILY_LLM_BUDGET_USD.
Health breaker — opens after 3 non-retryable failures in 60 seconds;
                 stays open for 60 seconds then auto-resets.
"""

from datetime import datetime, timezone

from deckgen.config import settings
from deckgen.redis_client import get_redis
from deckgen.llm.errors import LLMBudgetExceededError, LLMProviderUnhealthyError


def _seconds_until_midnight_utc() -> int:
    now = datetime.now(timezone.utc)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    # Tomorrow's midnight
    from datetime import timedelta
    tomorrow_midnight = midnight + timedelta(days=1)
    return max(1, int((tomorrow_midnight - now).total_seconds()))


async def _check_budget_breaker() -> None:
    redis = get_redis()
    today = datetime.now(timezone.utc).date().isoformat()

    # Fast path: check explicit breaker flag first
    if await redis.exists("breaker:llm:budget"):
        ttl = await redis.ttl("breaker:llm:budget")
        spent = await redis.get(f"counter:llm:spend:{today}")
        raise LLMBudgetExceededError(
            spent_usd=float(spent or 0),
            budget_usd=settings.daily_llm_budget_usd,
            retry_after_s=max(ttl, 0),
        )

    # Check current spend
    spend_raw = await redis.get(f"counter:llm:spend:{today}")
    if spend_raw is not None and float(spend_raw) >= settings.daily_llm_budget_usd:
        ttl = _seconds_until_midnight_utc()
        await redis.set("breaker:llm:budget", "open", ex=ttl)
        raise LLMBudgetExceededError(
            spent_usd=float(spend_raw),
            budget_usd=settings.daily_llm_budget_usd,
            retry_after_s=ttl,
        )


async def _check_health_breaker() -> None:
    redis = get_redis()
    if await redis.exists("breaker:llm:unhealthy"):
        ttl = await redis.ttl("breaker:llm:unhealthy")
        raise LLMProviderUnhealthyError(retry_after_s=max(ttl, 0))


async def check_breakers() -> None:
    """Check all circuit breakers. Raises if any breaker is open."""
    await _check_budget_breaker()
    await _check_health_breaker()


async def record_llm_failure() -> None:
    """Called from the exception path when a non-retryable provider error occurs.

    3 failures inside a 60-second window open the health breaker for 60 seconds.
    """
    redis = get_redis()
    count = await redis.incr("counter:llm:failures")
    if count == 1:
        await redis.expire("counter:llm:failures", 60)
    if count >= 3:
        await redis.set("breaker:llm:unhealthy", "open", ex=60)
