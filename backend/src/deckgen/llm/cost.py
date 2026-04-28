"""Cost tracking and call-context management for LLM calls.

Every LLM call wraps itself in `_call_context(call_type, model)`.
After a successful call the caller invokes `ctx.record(response)` with
the raw completion object so we can extract token usage and cost.

Two Redis counters per day:
  counter:llm:spend:{YYYY-MM-DD}               — global
  counter:llm:spend:user:{user_id}:{YYYY-MM-DD} — per-user (if available)

TTL: 36 h — enough window for the budget breaker, short enough not to pile up.
"""

import time
from contextvars import ContextVar
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import structlog
from litellm import completion_cost

from deckgen.redis_client import get_redis

logger = structlog.get_logger()

# Contextvars set by middleware (request_id.py and auth/dependencies.py).
# Default to None; cost tracking degrades gracefully when not set.
_request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
_user_id_var: ContextVar[str | None] = ContextVar("user_id", default=None)


def set_request_id(request_id: str) -> None:
    _request_id_var.set(request_id)


def set_user_id(user_id: str) -> None:
    _user_id_var.set(user_id)


def _current_request_id() -> str | None:
    return _request_id_var.get()


def _current_user_id() -> str | None:
    return _user_id_var.get()


@asynccontextmanager
async def _call_context(call_type: str, model: str):
    """Async context manager wrapping a single LLM call.

    Usage::

        async with _call_context("deck_generation", model=MODEL_HEAVY) as ctx:
            result = await _heavy.chat.completions.create(...)
            ctx.record(result)   # pass the raw completion / Pydantic result
    """
    start = time.monotonic()
    _captured: dict[str, Any] = {}

    class Ctx:
        @staticmethod
        def record(response: Any = None) -> None:
            """Record the raw completion response for cost accounting."""
            _captured["response"] = response

        # Alias used in spec's generate_* code
        record_tokens_and_cost = record

    try:
        yield Ctx
    finally:
        duration_ms = int((time.monotonic() - start) * 1000)
        response = _captured.get("response")

        # Extract usage — Instructor attaches ._raw_response; plain completions
        # are the response directly.
        raw = getattr(response, "_raw_response", response)
        cost_usd: float | None = None
        input_tokens: int | None = None
        output_tokens: int | None = None

        if raw is not None and hasattr(raw, "usage") and raw.usage is not None:
            try:
                cost_usd = completion_cost(completion_response=raw)
                input_tokens = raw.usage.prompt_tokens
                output_tokens = raw.usage.completion_tokens
            except Exception:
                pass  # cost estimation is best-effort

        if cost_usd is not None:
            today = datetime.now(timezone.utc).date().isoformat()
            redis = get_redis()
            user_id = _current_user_id()
            try:
                async with redis.pipeline(transaction=False) as pipe:
                    pipe.incrbyfloat(f"counter:llm:spend:{today}", cost_usd)
                    pipe.expire(f"counter:llm:spend:{today}", 60 * 60 * 36)
                    if user_id:
                        pipe.incrbyfloat(
                            f"counter:llm:spend:user:{user_id}:{today}", cost_usd
                        )
                        pipe.expire(
                            f"counter:llm:spend:user:{user_id}:{today}", 60 * 60 * 36
                        )
                    await pipe.execute()
            except Exception:
                pass  # Redis failure must never break the LLM call path

            logger.info(
                "llm.call",
                call_type=call_type,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=round(cost_usd, 6),
                duration_ms=duration_ms,
                request_id=_current_request_id(),
                user_id=user_id,
            )
        else:
            logger.info(
                "llm.call.failed",
                call_type=call_type,
                model=model,
                duration_ms=duration_ms,
                request_id=_current_request_id(),
            )
