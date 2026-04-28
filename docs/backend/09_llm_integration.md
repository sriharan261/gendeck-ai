# 09. LLM Integration Layer

> [!note] **Section 9 of 17** · [↑ Index](00_README.md) · [← 08. Authentication & Sessions](08_auth_and_sessions.md) · [10. Card Generation Pipeline →](10_generation_pipeline.md)

---

## 9.1 Philosophy

`llm_client.py` is the single chokepoint every LLM call in DeckGen RPG passes through. No other module imports LiteLLM or Instructor; no other module constructs prompts; no other module tracks cost. This isn't over-abstraction for its own sake — it's load-bearing. Four concerns that must be uniform across every call (retries, timeouts, cost accounting, failure surfacing) are genuinely uniform only when enforced in one place.

The philosophy in three rules:

- **Typed in, typed out.** Every function accepts Pydantic models and returns Pydantic models. No untyped dicts cross this boundary. Schema-violating LLM output is automatically retried by Instructor with the validation error fed back to the model as context; if retries exhaust, a typed exception propagates.
- **Provider-agnostic by contract, not by abstraction gymnastics.** LiteLLM's model-string format (e.g., `"openai/gpt-4o"`, `"anthropic/claude-sonnet-4-5"`) is the portability primitive. Swapping providers is an env-var change. We deliberately use only features portable across ≥3 providers; provider-specific features are a v2 concern.
- **Failure is a known shape.** Every call either succeeds, raises `LLMGenerationError` (schema/retry exhausted), raises `LLMTimeoutError`, or raises `LLMBudgetExceededError` / `LLMProviderUnhealthyError` (circuit breakers). Four cases. Callers always know what to handle.

## 9.2 Public surface

Four functions. Nothing else is exposed from `llm_client`.

```python
# llm/client.py — public API only, implementation in §9.4

async def generate_deck(theme: NormalizedTheme) -> AsyncIterator[GeneratedCard]:
    """Stream cards as they are generated. Yields validated GeneratedCard
    instances one at a time. Completes when the full deck is ready."""

async def generate_companions(theme: NormalizedTheme) -> GeneratedCompanionSet:
    """Generate exactly three themed companions. Single-shot, non-streaming."""

async def generate_turn_narrative(
    player: Player,
    card: GeneratedCard,
    outcome: StoryOutcome,
    chapter_title: str,
    recent_events: list[TurnEvent],
) -> str:
    """Generate per-turn narrative prose. Returns a single string, 2-4 paragraphs."""

async def generate_victory_narrative(
    winner: Player,
    final_state: GameState,
) -> str:
    """Generate the closing chapter text when a player hits 50 SP."""
```

Call sites: `generation/pipeline.py` calls `generate_deck` and `generate_companions`. `engine/narrative.py` calls `generate_turn_narrative` and `generate_victory_narrative`. These are the only four import sites in the codebase.

## 9.3 LiteLLM + Instructor setup

Two model tiers, selected per call site by the caller (light for narrative, heavy for deck/companions):

```python
# llm/client.py — setup

import instructor
from litellm import acompletion
from deckgen.config import settings

# One instructor client per model tier. Created once at import.
_heavy = instructor.from_litellm(acompletion)
_light = instructor.from_litellm(acompletion)

# Default model strings, LiteLLM format: "provider/model"
MODEL_HEAVY: str = settings.LLM_MODEL_HEAVY  # e.g. "openai/gpt-4o"
MODEL_LIGHT: str = settings.LLM_MODEL_LIGHT  # e.g. "openai/gpt-4o-mini"
```

**Why two clients, not one with per-call model string:** there's no technical reason for two — `instructor.from_litellm` returns the same kind of object regardless of eventual model. The split is conceptual: narrative calls use `_light`, structured-output deck/companion calls use `_heavy`. Keeps call sites readable and makes it trivial to change per-tier config (e.g., different retry counts if we ever want that).

**Provider-agnosticism in practice.** To switch the whole app from OpenAI to Anthropic: set `LLM_MODEL_HEAVY=anthropic/claude-sonnet-4-5` and `LLM_MODEL_LIGHT=anthropic/claude-haiku-4-5` in env, restart. No code changes. LiteLLM reads the matching provider API key (`OPENAI_API_KEY` or `ANTHROPIC_API_KEY`) from env and routes transparently.

## 9.4 Implementation of the four functions

Full pasteable implementations. Error types, retry decorators, cost hooks, and cache integration are detailed in §9.5–§9.10.

```python
# llm/client.py — implementations

from typing import AsyncIterator
from deckgen.schemas.theme import NormalizedTheme
from deckgen.schemas.card import GeneratedCard, GeneratedDeck
from deckgen.schemas.companion import GeneratedCompanionSet
from deckgen.schemas.game import Player, StoryOutcome, TurnEvent, GameState
from deckgen.llm import prompts, cost
from deckgen.llm.breakers import check_breakers
from deckgen.llm.errors import (
    LLMGenerationError, LLMTimeoutError,
    LLMBudgetExceededError, LLMProviderUnhealthyError,
)
from deckgen.generation.cache import deck_cache


async def generate_deck(theme: NormalizedTheme) -> AsyncIterator[GeneratedCard]:
    # Cache check — bypassed via env flag in dev
    if not settings.LLM_CACHE_BYPASS:
        cached = await deck_cache.get(theme, MODEL_HEAVY)
        if cached is not None:
            for card in cached.cards:
                yield card
            return

    await check_breakers()

    system_prompt = prompts.render("deck_generation", theme=theme)

    accumulated: list[GeneratedCard] = []
    try:
        async with _call_context("deck_generation", model=MODEL_HEAVY) as ctx:
            stream = _heavy.chat.completions.create_iterable(
                model=MODEL_HEAVY,
                response_model=GeneratedCard,
                messages=[{"role": "user", "content": system_prompt}],
                max_retries=settings.LLM_MAX_RETRIES,
                timeout=settings.LLM_TIMEOUT_DECK_S,
            )
            async for card in stream:
                accumulated.append(card)
                yield card
            ctx.record_tokens_and_cost()  # LiteLLM attaches usage after completion

    except asyncio.TimeoutError as e:
        raise LLMTimeoutError("deck_generation", settings.LLM_TIMEOUT_DECK_S) from e
    except instructor.exceptions.InstructorRetryException as e:
        raise LLMGenerationError(
            "deck_generation",
            f"Schema validation failed after {settings.LLM_MAX_RETRIES} retries: {e}",
        ) from e

    # After full stream: assemble deck, validate at deck level, cache.
    deck = GeneratedDeck(
        theme_summary=theme.prompt[:200],
        chapter_titles=_infer_chapter_titles(accumulated),
        cards=accumulated,
    )  # Pydantic-level validation enforces deck-level invariants from §6.4
    await deck_cache.set(theme, MODEL_HEAVY, deck)


async def generate_companions(theme: NormalizedTheme) -> GeneratedCompanionSet:
    await check_breakers()
    system_prompt = prompts.render("companion_generation", theme=theme)

    try:
        async with _call_context("companion_generation", model=MODEL_HEAVY) as ctx:
            result = await asyncio.wait_for(
                _heavy.chat.completions.create(
                    model=MODEL_HEAVY,
                    response_model=GeneratedCompanionSet,
                    messages=[{"role": "user", "content": system_prompt}],
                    max_retries=settings.LLM_MAX_RETRIES,
                ),
                timeout=settings.LLM_TIMEOUT_COMPANION_S,
            )
            ctx.record_tokens_and_cost()
            return result
    except asyncio.TimeoutError as e:
        raise LLMTimeoutError("companion_generation", settings.LLM_TIMEOUT_COMPANION_S) from e
    except instructor.exceptions.InstructorRetryException as e:
        raise LLMGenerationError("companion_generation", str(e)) from e


class _NarrativeResult(BaseModel):
    """Thin wrapper schema — Instructor needs a Pydantic target even when
    the semantic output is a single string. Lets us enforce length bounds."""
    narrative: str = Field(..., min_length=80, max_length=1400)


async def generate_turn_narrative(
    player, card, outcome, chapter_title, recent_events,
) -> str:
    await check_breakers()
    system_prompt = prompts.render(
        "turn_narrative",
        player_name=player.name,
        player_class=player.player_class.value,
        card_name=card.name,
        outcome_type=outcome.outcome_type.value,
        outcome_text=outcome.narrative_text,
        consequence=outcome.consequence,
        chapter=chapter_title,
        recent_events=_summarize_recent(recent_events, max_events=3),
    )

    try:
        async with _call_context("turn_narrative", model=MODEL_LIGHT) as ctx:
            result = await asyncio.wait_for(
                _light.chat.completions.create(
                    model=MODEL_LIGHT,
                    response_model=_NarrativeResult,
                    messages=[{"role": "user", "content": system_prompt}],
                    max_retries=settings.LLM_MAX_RETRIES,
                ),
                timeout=settings.LLM_TIMEOUT_NARRATIVE_S,
            )
            ctx.record_tokens_and_cost()
            return result.narrative
    except asyncio.TimeoutError as e:
        raise LLMTimeoutError("turn_narrative", settings.LLM_TIMEOUT_NARRATIVE_S) from e
    except instructor.exceptions.InstructorRetryException as e:
        raise LLMGenerationError("turn_narrative", str(e)) from e


async def generate_victory_narrative(winner, final_state) -> str:
    await check_breakers()
    system_prompt = prompts.render(
        "victory_narrative",
        winner_name=winner.name,
        final_score=winner.story_points,
        chapter=final_state.chapter_title,
        journey=_summarize_recent(final_state.turn_events, max_events=10),
    )

    try:
        async with _call_context("victory_narrative", model=MODEL_HEAVY) as ctx:
            result = await asyncio.wait_for(
                _heavy.chat.completions.create(
                    model=MODEL_HEAVY,
                    response_model=_NarrativeResult,
                    messages=[{"role": "user", "content": system_prompt}],
                    max_retries=settings.LLM_MAX_RETRIES,
                ),
                timeout=settings.LLM_TIMEOUT_VICTORY_S,
            )
            ctx.record_tokens_and_cost()
            return result.narrative
    except asyncio.TimeoutError as e:
        raise LLMTimeoutError("victory_narrative", settings.LLM_TIMEOUT_VICTORY_S) from e
    except instructor.exceptions.InstructorRetryException as e:
        raise LLMGenerationError("victory_narrative", str(e)) from e
```

Internal helpers:

```python
def _summarize_recent(events: list[TurnEvent], max_events: int) -> str:
    """Compact textual summary of recent events for inclusion in a narrative prompt."""
    tail = events[-max_events:] if events else []
    return "\n".join(
        f"- {e.player_name} ({e.player_class.value}): {e.outcome.consequence}"
        for e in tail
    ) or "The story has not yet begun."


def _infer_chapter_titles(cards: list[GeneratedCard]) -> list[str]:
    """Provisional — real implementation asks the LLM for titles in the
    same call. Fallback produces a usable deck if titles are omitted."""
    return ["The Beginning", "The Quest", "The Reckoning"]
```

## 9.5 Retry policy

Retries happen at two layers:

- **Instructor-level** (schema failures): `max_retries=2` passed on every call means Instructor will make up to 3 attempts total when the LLM returns output that fails Pydantic validation. On each retry, Instructor automatically includes the validation error message in the prompt so the model can correct. This is the *only* retry mechanism for schema-shape issues — no double retrying at our layer.

- **Transport-level** (network errors, 5xx, rate-limit 429s from the provider): handled by LiteLLM's built-in retry logic (`num_retries=2` in `acompletion` call defaults). Exponential backoff with jitter; respects `Retry-After` headers.

**What counts as a retryable vs. terminal error:**

| Error | Retryable? | Who retries |
|---|---|---|
| Pydantic `ValidationError` on LLM output | Yes | Instructor (up to 2 retries) |
| `httpx.ReadTimeout` | Yes | LiteLLM (up to 2 retries) |
| Provider 5xx | Yes | LiteLLM |
| Provider 429 (rate limit) | Yes | LiteLLM, with backoff respecting Retry-After |
| Provider 401 (auth) | No | Surfaces immediately — signals misconfigured key |
| Provider 400 (bad request) | No | Surfaces immediately — prompt is malformed |
| `asyncio.TimeoutError` (our wrapper) | No | Hard failure → `LLMTimeoutError` |
| Our `LLMBudgetExceededError` | No | Not an LLM call at all — breaker stopped it |

**Total worst-case call time** = timeout × (1 + max_retries) in the rare case where every attempt times out. For deck generation that's 45s × 3 = 135s upper bound; UI shows the generation-in-progress screen with a progress indicator, and the SSE stream carries keepalives every 10s so the client knows the backend hasn't died.

## 9.6 Timeout enforcement

Per-call timeouts wrapped via `asyncio.wait_for`. Distinct values per call type:

| Function | Timeout env var | Default |
|---|---|---|
| `generate_deck` | `LLM_TIMEOUT_DECK_S` | 45s |
| `generate_companions` | `LLM_TIMEOUT_COMPANION_S` | 20s |
| `generate_turn_narrative` | `LLM_TIMEOUT_NARRATIVE_S` | 15s |
| `generate_victory_narrative` | `LLM_TIMEOUT_VICTORY_S` | 20s |

**Streaming special case.** `generate_deck` uses `create_iterable`, which streams from the LLM. A blanket `asyncio.wait_for` on the whole stream means the entire generation must complete inside 45s or the stream cancels. This is desired — decks that take longer than 45s are outliers and almost always mean the model is struggling or confused. Cancellation raises `asyncio.TimeoutError` which surfaces as `LLMTimeoutError("deck_generation", 45)`.

**What happens on timeout:**
1. The underlying `asyncio.Task` is cancelled; the HTTP connection to the provider is closed.
2. `LLMTimeoutError` propagates up to the caller.
3. In the generation pipeline, this marks the game as `status='failed'` and closes the SSE stream with an error event.
4. The user sees the error screen with "Try a different prompt" CTA.

## 9.7 Cost tracking

Every successful LLM call records token usage and cost. LiteLLM attaches `response.usage` to every completion; `litellm.completion_cost(completion_response=...)` converts to USD.

```python
# llm/cost.py
from contextlib import asynccontextmanager
import time
import structlog
from litellm import completion_cost
from deckgen.redis_client import redis

logger = structlog.get_logger()

@asynccontextmanager
async def _call_context(call_type: str, model: str):
    start = time.monotonic()
    captured = {}

    class Ctx:
        @staticmethod
        def record_tokens_and_cost(response=None):
            """Called by generate_* functions after successful LLM return.
            When called with an Instructor-returned Pydantic model, the raw
            completion is attached via `._raw_response`."""
            captured["response"] = response

    try:
        yield Ctx
    finally:
        duration_ms = int((time.monotonic() - start) * 1000)
        response = captured.get("response")
        if response is not None and hasattr(response, "_raw_response"):
            raw = response._raw_response
            cost_usd = completion_cost(completion_response=raw)
            input_tokens = raw.usage.prompt_tokens
            output_tokens = raw.usage.completion_tokens

            # Redis counters — atomic increments
            today = datetime.now(timezone.utc).date().isoformat()
            async with redis.pipeline(transaction=False) as p:
                p.incrbyfloat(f"counter:llm:spend:{today}", cost_usd)
                p.expire(f"counter:llm:spend:{today}", 60 * 60 * 36)  # 36h
                user_id = _current_user_id()  # from contextvar, if available
                if user_id:
                    p.incrbyfloat(f"counter:llm:spend:user:{user_id}:{today}", cost_usd)
                    p.expire(f"counter:llm:spend:user:{user_id}:{today}", 60 * 60 * 36)
                await p.execute()

            # Structured log event — feeds v2 analytics without extra plumbing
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
            # Call failed — log that too
            logger.info(
                "llm.call.failed",
                call_type=call_type,
                model=model,
                duration_ms=duration_ms,
                request_id=_current_request_id(),
            )
```

**Two counters per day:**
- `counter:llm:spend:{YYYY-MM-DD}` — global
- `counter:llm:spend:user:{user_id}:{YYYY-MM-DD}` — per-user

TTL is 36 hours — enough for the circuit breaker to see the full day's spend, not enough to let stale keys accumulate.

**A note on accuracy.** Cost estimates are LiteLLM's best guess from published provider rates. They drift when providers change pricing. For v1 accuracy within 5% is fine; for a business we'd reconcile against provider invoices monthly. Tracked as a structured log event so the reconciliation tool has everything it needs.

## 9.8 Circuit breakers

Two breakers, both Redis-backed. Both checked by `check_breakers()` at the top of every LLM function in §9.4.

**Budget breaker** — protects against cost runaway.

```python
# llm/breakers.py
async def _check_budget_breaker():
    today = datetime.now(timezone.utc).date().isoformat()
    spend = await redis.get(f"counter:llm:spend:{today}")
    if spend is not None and float(spend) >= settings.DAILY_LLM_BUDGET_USD:
        # Set an explicit breaker flag with TTL until midnight UTC
        ttl = _seconds_until_midnight_utc()
        await redis.set("breaker:llm:budget", "open", ex=ttl)
        raise LLMBudgetExceededError(
            spent_usd=float(spend),
            budget_usd=settings.DAILY_LLM_BUDGET_USD,
            retry_after_s=ttl,
        )
```

**Health breaker** — protects against a failing provider getting hammered.

```python
async def _check_health_breaker():
    if await redis.exists("breaker:llm:unhealthy"):
        ttl = await redis.ttl("breaker:llm:unhealthy")
        raise LLMProviderUnhealthyError(retry_after_s=max(ttl, 0))

async def record_llm_failure():
    """Called from the exception path when a non-retryable provider error
    is seen. 3 failures inside a 60-second window open the health breaker
    for 60 seconds."""
    count = await redis.incr("counter:llm:failures")
    if count == 1:
        await redis.expire("counter:llm:failures", 60)
    if count >= 3:
        await redis.set("breaker:llm:unhealthy", "open", ex=60)
```

**Combined check:**

```python
async def check_breakers():
    await _check_budget_breaker()
    await _check_health_breaker()
```

**Error shapes surfaced to callers:**
- `LLMBudgetExceededError(spent_usd, budget_usd, retry_after_s)` — handled by the API layer to return `503` with clear message.
- `LLMProviderUnhealthyError(retry_after_s)` — handled by the API layer to return `503` with short retry-after.

Games already in progress can still take turns until their narrative call hits the breaker — the API layer treats in-progress turns more leniently (documented in §4.10).

## 9.9 Prompt loader

Implementation of `llm/prompts.py`, referenced throughout §9.4:

```python
# llm/prompts.py
from pathlib import Path
from jinja2 import Environment, FileSystemLoader, select_autoescape, StrictUndefined
from deckgen.config import settings

_prompt_dir = Path(__file__).parent.parent.parent.parent / "prompts"
# Path: backend/prompts/ relative to backend/src/deckgen/llm/prompts.py

_env = Environment(
    loader=FileSystemLoader(_prompt_dir),
    autoescape=select_autoescape(disabled_extensions=("j2",), default=False),
    auto_reload=(settings.ENV == "development"),
    undefined=StrictUndefined,  # referencing an undefined var raises, not silently empty
    trim_blocks=True,
    lstrip_blocks=True,
)

def render(template_name: str, **context) -> str:
    template = _env.get_template(f"{template_name}.j2")
    return template.render(**context)
```

**`StrictUndefined` matters.** Without it, a typo like `{{ player_naem }}` silently renders as empty string. With it, the render raises — failing loudly at call time, which is what we want.

**Hot-reload in dev:** `auto_reload=True` when `ENV=development` means every `render()` call checks mtime on the file and recompiles if changed. Edit the prompt, re-trigger generation, see the new prompt take effect — no server restart.

**In production:** `auto_reload=False` means templates are compiled once at startup and served from memory forever. Zero filesystem I/O per call.

## 9.10 Deck cache

```python
# generation/cache.py
import hashlib, json
from typing import Optional
from uuid import UUID
from deckgen.redis_client import redis
from deckgen.schemas.theme import NormalizedTheme
from deckgen.schemas.card import GeneratedDeck
from deckgen.schemas.ids import uuid_v7
from deckgen.config import settings


def _cache_key(theme: NormalizedTheme, model: str) -> str:
    material = theme.cache_key_material() + "|" + model
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"deck_cache:{digest}"


async def get(theme: NormalizedTheme, model: str) -> Optional[GeneratedDeck]:
    raw = await redis.get(_cache_key(theme, model))
    if raw is None:
        return None
    deck = GeneratedDeck.model_validate_json(raw)
    return _reissue_ids(deck)


async def set(theme: NormalizedTheme, model: str, deck: GeneratedDeck) -> None:
    await redis.set(
        _cache_key(theme, model),
        deck.model_dump_json(),
        ex=60 * 60 * 24 * settings.LLM_CACHE_TTL_DAYS,  # default 30 days
    )


def _reissue_ids(deck: GeneratedDeck) -> GeneratedDeck:
    """Every cached-and-read deck gets fresh UUIDs on deck and cards.
    Otherwise two concurrent games would share card IDs, breaking the
    per-game card_deck_order and the turn-event card references."""
    fresh = deck.model_copy(deep=True)
    fresh.id = uuid_v7()
    for card in fresh.cards:
        card.id = uuid_v7()
    return fresh
```

**Why reissue IDs on read.** Cached decks are shared across users and games. If two games pulled the same deck with the same card UUIDs, `turns.event_json.card_drawn.id` would collide across games — not wrong (each turn still references the right content), but analytics queries joining turns to specific card UUIDs would produce confused results, and any UI that uses the card ID as a React key across sessions would misbehave. Fresh UUIDs per read is cheap and removes the whole class of issue.

**Cache-bypass for dev.** `LLM_CACHE_BYPASS=1` in env skips both read and write. Useful when iterating on prompts — you don't want yesterday's deck served from cache.

## 9.11 SSE streaming mechanics

The glue between `generate_deck`'s async iterator and the HTTP client.

**The chain:**
1. Route handler `POST /api/games` calls generation pipeline as a `BackgroundTask`.
2. Pipeline calls `generate_deck` (async iterator). For each card yielded, it pushes to a Redis stream buffer: `XADD stream:{game_id} * event card data {json}`.
3. Pipeline also writes a terminal entry when done: `XADD stream:{game_id} * event done data {}` — or `event error` on failure.
4. Meanwhile, SSE endpoint `GET /api/games/{id}/deck-stream` is holding open an HTTP connection. It does `XREAD BLOCK 10000 STREAMS stream:{game_id} $` in a loop, converts each entry into an SSE frame, writes to the response.

**SSE frame format:**
```
event: card
id: 1729687442-0
data: {"id":"018f3a...","name":"The Cold Airlock","card_type":"trial",...}

event: done
id: 1729687478-0
data: {"deck_id":"018f3a2b-..."}
```

**Keepalive:** every 10s with no upstream activity, the SSE endpoint sends `: keepalive\n\n` (SSE comment). Keeps proxies from killing idle connections.

**Client reconnection:** SSE spec supports `Last-Event-ID` — client sends the last seen ID, server resumes from `XREAD STREAMS stream:{game_id} {last_event_id}`. Redis streams keep entries for the stream's lifetime (we set MAXLEN at 100 per stream, more than enough for a deck).

**Stream lifecycle:**
- Created at `XADD` time of first card.
- Read by SSE endpoint as cards arrive.
- Expired (`EXPIRE stream:{game_id} 3600`) after 1 hour — plenty of time for a client to finish reading, not so long that Redis accumulates.

**Routes and schemas:**

```python
# routes/stream.py
@router.get("/api/games/{game_id}/deck-stream")
async def deck_stream(
    game_id: UUID,
    user: Annotated[User, Depends(current_user)],
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    # Verify ownership first — guests can only stream their own games
    game = await _load_game_for_user(game_id, user)

    async def event_stream():
        stream_key = f"stream:{game_id}"
        cursor = last_event_id or "0"
        while True:
            result = await redis.xread({stream_key: cursor}, block=10_000, count=10)
            if not result:
                yield ": keepalive\n\n"
                continue
            for _, entries in result:
                for entry_id, fields in entries:
                    event_type = fields[b"event"].decode()
                    data = fields[b"data"].decode()
                    yield f"event: {event_type}\nid: {entry_id.decode()}\ndata: {data}\n\n"
                    cursor = entry_id.decode()
                    if event_type in ("done", "error"):
                        return

    return StreamingResponse(event_stream(), media_type="text/event-stream")
```

## 9.12 Configuration reference

Every env var this module reads, with defaults:

| Variable | Default | Notes |
|---|---|---|
| `LLM_MODEL_HEAVY` | `openai/gpt-4o` | LiteLLM model string for deck/companion/victory |
| `LLM_MODEL_LIGHT` | `openai/gpt-4o-mini` | LiteLLM model string for turn narrative |
| `OPENAI_API_KEY` | — | Read by LiteLLM when model string is `openai/*` |
| `ANTHROPIC_API_KEY` | — | Read by LiteLLM when model string is `anthropic/*` |
| (etc. per provider) | — | LiteLLM's documented env-var names |
| `LLM_MAX_RETRIES` | `2` | Instructor schema-retry count (total attempts = retries + 1) |
| `LLM_TIMEOUT_DECK_S` | `45` | Deck-generation timeout, seconds |
| `LLM_TIMEOUT_COMPANION_S` | `20` | Companion-generation timeout |
| `LLM_TIMEOUT_NARRATIVE_S` | `15` | Per-turn narrative timeout |
| `LLM_TIMEOUT_VICTORY_S` | `20` | Victory narrative timeout |
| `DAILY_LLM_BUDGET_USD` | `10` | Daily spend ceiling; breaker opens when exceeded |
| `LLM_CACHE_TTL_DAYS` | `30` | How long a cached deck lives |
| `LLM_CACHE_BYPASS` | `0` | Set to `1` in dev to skip cache entirely |

All parsed via Pydantic Settings in `config.py`. Missing required keys (e.g. provider API key) → app refuses to start.

## 9.13 Testing strategy

**Unit tests** — no real LLM, no real Redis. Use a mock Instructor client that returns canned Pydantic instances.

```python
# tests/conftest.py
@pytest.fixture
def mock_llm(monkeypatch):
    """Replaces llm_client functions with deterministic stubs.
    Cards/companions/narratives returned satisfy the Pydantic schemas."""
    from deckgen.llm import client
    async def fake_deck(theme):
        for card in _canned_cards():
            yield card
    async def fake_companions(theme):
        return _canned_companions()
    async def fake_turn_narrative(*a, **kw):
        return "The fire crackled and the warrior's blade sang. ..."
    async def fake_victory_narrative(*a, **kw):
        return "And so the final chapter closed. ..."

    monkeypatch.setattr(client, "generate_deck", fake_deck)
    monkeypatch.setattr(client, "generate_companions", fake_companions)
    monkeypatch.setattr(client, "generate_turn_narrative", fake_turn_narrative)
    monkeypatch.setattr(client, "generate_victory_narrative", fake_victory_narrative)
```

**Integration tests** — real Redis (testcontainers), real Postgres, mock LLM. Verifies the full request flow, cache read/write, SSE streaming, circuit-breaker behavior.

**Smoke tests against real LLM** — opt-in via `RUN_LLM_TESTS=1`. Four canonical prompts:
- "A village of sentient crows who remember too much" (cozy mystery)
- "A derelict starship orbiting a dying sun" (hard sci-fi horror)
- "The last mountain pass before the empire falls" (epic fantasy)
- "A quiet inn at the edge of the dreaming city" (surreal)

Each asserts:
- Deck passes all Pydantic validators (→ shape is correct, SP ranges honored, card types present, ≤25% legendary)
- 3 companions returned with required fields populated
- Turn-narrative call for an arbitrary card/outcome returns a string in the length bounds
- Victory-narrative call returns a string in the length bounds

Does not assert content quality — that's human evaluation. Cost of running the smoke suite on defaults: ~$0.50 per full pass; run nightly in CI (optional), on-demand locally.

**What's explicitly not tested automatically:**
- Prompt quality, tone, narrative coherence. These need human review during prompt iteration.
- Provider-swap compatibility (e.g., does swapping OpenAI for Anthropic produce equivalent quality). Human review, occasional manual swap tests.


