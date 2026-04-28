# 10. Card Generation Pipeline

> [!note] **Section 10 of 17** · [↑ Index](00_README.md) · [← 09. LLM Integration Layer](09_llm_integration.md) · [11. Game Engine →](11_game_engine.md)

---

## 10.1 Philosophy

The generation pipeline is the orchestrator that sits between the user's prompt and the Game Engine hand-off. It does six things in order: normalize the theme, decide whether to serve from cache or generate, run generation (parallel deck + companions), apply sanity checks, persist the game row, and signal completion via SSE.

Implemented as flat async functions in `generation/pipeline.py` — no class, no instance state, no dependency injection framework. The file is the only place in the backend that imports both `llm/*` (for generation) and `models/*` (for persistence). Everything else sits cleanly on one side of that line.

**Failure philosophy:** fail whole, fail fast, fail visibly. Any non-trivial generation failure marks the game `status='failed'`, writes a terminal error event to the SSE stream, and surfaces a clear "try a different prompt" screen to the user. No half-states where a game has a deck but no companions.

## 10.2 End-to-end flow

```mermaid
sequenceDiagram
    participant Client
    participant Route as routes/games.py
    participant Pipeline as generation/pipeline.py
    participant Cache as generation/cache.py
    participant LLM as llm/client.py
    participant DB as Postgres
    participant Stream as Redis stream

    Client->>Route: POST /api/games {theme}
    Route->>DB: INSERT games (status='generating')
    Route->>Client: 202 {game_id, stream_url}
    Route->>Pipeline: background_task(run_generation)
    Client->>Stream: GET /api/games/{id}/deck-stream (SSE)

    Pipeline->>Pipeline: normalize_theme()
    alt default theme (empty prompt)
        Pipeline->>Pipeline: load default fixture
    else cache hit
        Pipeline->>Cache: get(normalized, model)
        Cache-->>Pipeline: GeneratedDeck
    else cache miss
        par parallel generation
            Pipeline->>LLM: generate_deck_with_titles() [streaming]
            loop each card
                LLM-->>Pipeline: GeneratedCard
                Pipeline->>Stream: XADD event=card
            end
        and
            Pipeline->>LLM: generate_companions()
            LLM-->>Pipeline: GeneratedCompanionSet
        end
        Pipeline->>Cache: set(normalized, model, deck)
    end

    Pipeline->>Pipeline: sanity_checks()
    Pipeline->>DB: UPDATE games (status='ready', deck_json, players_json, ...)
    Pipeline->>Stream: XADD event=companions, event=done
    Client->>Client: transition to game screen
```

Key properties visible in the diagram:
- The route handler returns `202` to the client immediately; generation happens in the background.
- The SSE stream is opened by the client in parallel with generation starting — there's no window where the client has nothing to subscribe to.
- Deck streaming and companion generation happen in parallel; both must succeed for persistence to proceed.

## 10.3 Module surface

Three public functions exported from `generation/pipeline.py`. Everything else is private (underscore-prefixed).

```python
# generation/pipeline.py — public API

async def create_game(
    theme_input: ThemeInput,
    user_id: UUID,
    player_name: str,
) -> UUID:
    """Creates the games row in `generating` status, kicks off background
    generation, returns the game_id synchronously for the route handler
    to include in the 202 response."""

async def run_generation(game_id: UUID) -> None:
    """Background task entry point. Loads the game row, runs the full
    generation pipeline, persists results, emits SSE events, handles
    errors. Never raises — all failures are written to the game row
    and SSE stream."""

def is_default_theme(theme: NormalizedTheme) -> bool:
    """True if this theme should use the committed default-deck fixture
    instead of calling the LLM."""
```

The route handler calls `create_game` synchronously to get an ID back, then schedules `run_generation` as a `BackgroundTask`. No other module calls anything else in `generation/pipeline.py`.

## 10.4 Theme normalization

```python
# generation/pipeline.py — normalization

from deckgen.schemas.theme import ThemeInput, NormalizedTheme

def _normalize(theme_input: ThemeInput) -> NormalizedTheme:
    """Whitespace + case normalization only. Synonyms are not merged —
    'a derelict spaceship' and 'a derelict starship' produce distinct
    cache keys. That's deliberate: users who type similar prompts get
    slightly different decks, which is the right UX."""
    prompt = " ".join(theme_input.prompt.split()).strip()  # collapse whitespace
    motifs = sorted({m.strip().lower() for m in theme_input.motifs if m.strip()})
    setting = theme_input.setting.strip() if theme_input.setting else None
    return NormalizedTheme(
        prompt=prompt,
        tone=theme_input.tone,
        motifs=motifs,
        setting=setting,
    )
```

**Why not stemming or synonym-merging.** Three reasons. First, keeps the cache semantics exact: two users typing identical text get the same deck, period. Second, avoids pulling in spaCy / NLTK as dependencies for marginal cache-hit gain. Third, LLM-based "canonical prompt" defeats the "cache is free" property — we'd be paying for a call to decide whether to skip a call.

## 10.5 Default theme handling

The empty or whitespace-only prompt maps to the default Forgotten Realm theme, served from a committed fixture without any LLM call.

**Fixture location:** `backend/fixtures/default_deck.json` and `backend/fixtures/default_companions.json`. Both commit-tracked, both validated at test time against the Pydantic schemas.

**Fixture shape** (excerpt):

```json
// backend/fixtures/default_deck.json
{
  "theme_summary": "The world of Eldermere — a classical high-fantasy realm of oaths, ruins, and the slow turning of ages.",
  "chapter_titles": [
    "The Gathering Storm",
    "Shadows on the Road",
    "The Heart of the Ruin"
  ],
  "cards": [
    {
      "name": "The Wayfarer's Shrine",
      "card_type": "discovery",
      "rarity": "common",
      "icon": "🗿",
      "scene_description": "A weathered shrine at the fork of three roads, ...",
      "triumph": { "outcome_type": "triumph", ... },
      "mixed":   { "outcome_type": "mixed",   ... },
      "peril":   { "outcome_type": "peril",   ... }
    }
    // ... ~22 cards total, ported from the base game's static deck
  ]
}
```

```json
// backend/fixtures/default_companions.json
{
  "companions": [
    { "name": "Grimshaw", "epithet": "the Ironhand", "player_class": "warrior", "avatar": "⚔️", "personality": "Gruff, loyal, speaks in short sentences." },
    { "name": "Sera",     "epithet": "the Shadow",   "player_class": "rogue",   "avatar": "🗡️", "personality": "Quick-witted, skeptical, saves quips for bad moments." },
    { "name": "Elder Theron", "epithet": "the Gentle", "player_class": "healer", "avatar": "🌿", "personality": "Calm, bookish, quietly amused by his companions." }
  ]
}
```

**Loader and detection:**

```python
# generation/pipeline.py — default theme

from pathlib import Path
import json

_FIXTURE_DIR = Path(__file__).parent.parent.parent.parent / "fixtures"

def is_default_theme(theme: NormalizedTheme) -> bool:
    return theme.prompt == "" and not theme.motifs and theme.setting is None

def _load_default_deck() -> GeneratedDeck:
    raw = (_FIXTURE_DIR / "default_deck.json").read_text(encoding="utf-8")
    deck_data = json.loads(raw)
    deck = GeneratedDeck.model_validate(deck_data)
    # Reissue UUIDs — fixture has no IDs, or old ones; either way, fresh for this game
    deck.id = uuid_v7()
    for card in deck.cards:
        card.id = uuid_v7()
    return deck

def _load_default_companions() -> GeneratedCompanionSet:
    raw = (_FIXTURE_DIR / "default_companions.json").read_text(encoding="utf-8")
    return GeneratedCompanionSet.model_validate(json.loads(raw))
```

**Regenerating the fixture.** If the base-game static deck changes, `backend/scripts/seed_default_theme.py` regenerates the two JSON files. The script is manual — run it, commit the diff, review in PR. The fixture is source code, not data.

**Why a fixture instead of a Redis cache seed:** (1) it's in code review, (2) no Redis dependency for the empty-prompt path, (3) serves as a reference shape for Claude Code while building the rest of the app, (4) surviving Redis flushes for free.

## 10.6 Deck-with-titles schema

Resolving the stub from §9.4. The deck-generation call returns titles and cards together via a streaming iterable pattern.

```python
# schemas/card.py — addition to what's already defined

class GeneratedDeckEnvelope(BaseModel):
    """Streaming-friendly container: titles produced first (small, cheap),
    followed by cards one at a time. Instructor's create_partial yields
    progressively-filled instances of this model."""
    chapter_titles: list[str] = Field(..., min_length=3, max_length=10)
    cards: list[GeneratedCard] = Field(..., min_length=18, max_length=40)
    theme_summary: str = Field(..., min_length=10, max_length=200)

    # Deck-level validators from §6.4 apply here too (unique names, rarity
    # distribution, all card types present) — copy the @model_validators
    # over or factor into a shared mixin.
```

**Why envelope + `create_partial`** instead of the original `create_iterable[GeneratedCard]`:

- `create_iterable` yields one fully-validated card at a time, but there's no natural place for non-card fields (titles, theme summary) to arrive.
- `create_partial` yields progressively-more-complete instances of a single model as the LLM generates tokens. It's ideal for the "titles + streaming cards" shape.
- Each yield gives the pipeline a snapshot of the envelope as-of-now. The pipeline watches the `cards` list and emits a new card to SSE each time the list grows.

```python
# llm/client.py — replaces §9.4's generate_deck

async def generate_deck_with_titles(
    theme: NormalizedTheme,
) -> AsyncIterator[tuple[Literal["card", "titles", "done"], Any]]:
    """Streams a sequence of events. Callers receive:
        ('titles', list[str])           once, early in the stream
        ('card', GeneratedCard)         for each card as it completes
        ('done', GeneratedDeckEnvelope) once at the end, fully validated

    The 'titles' event is fired the first time chapter_titles appears
    non-empty in the partial stream. The 'card' event fires when a new
    item appears in the cards list. 'done' fires when streaming ends
    and the full envelope is available."""

    await check_breakers()
    system_prompt = prompts.render("deck_generation", theme=theme)
    emitted_titles = False
    emitted_cards = 0

    try:
        async with _call_context("deck_generation", model=MODEL_HEAVY) as ctx:
            stream = _heavy.chat.completions.create_partial(
                model=MODEL_HEAVY,
                response_model=GeneratedDeckEnvelope,
                messages=[{"role": "user", "content": system_prompt}],
                max_retries=settings.LLM_MAX_RETRIES,
                timeout=settings.LLM_TIMEOUT_DECK_S,
            )
            async for partial in stream:
                if not emitted_titles and len(partial.chapter_titles or []) >= 3:
                    yield ("titles", list(partial.chapter_titles))
                    emitted_titles = True
                while len(partial.cards or []) > emitted_cards:
                    card = partial.cards[emitted_cards]
                    # Skip partially-formed cards that don't yet validate
                    if _card_appears_complete(card):
                        yield ("card", card)
                        emitted_cards += 1
                    else:
                        break
            # Stream complete — final full validation happens here
            final = GeneratedDeckEnvelope.model_validate(partial.model_dump())
            ctx.record_tokens_and_cost()
            yield ("done", final)

    except asyncio.TimeoutError as e:
        raise LLMTimeoutError("deck_generation", settings.LLM_TIMEOUT_DECK_S) from e
    except instructor.exceptions.InstructorRetryException as e:
        raise LLMGenerationError("deck_generation", str(e)) from e


def _card_appears_complete(card) -> bool:
    """Cheap heuristic: card is complete when all three outcomes have
    non-empty narrative_text. Skips yielding cards mid-generation."""
    try:
        return all([
            card.name,
            card.scene_description,
            card.triumph and card.triumph.narrative_text,
            card.mixed and card.mixed.narrative_text,
            card.peril and card.peril.narrative_text,
        ])
    except AttributeError:
        return False
```

This supersedes §9's simpler `generate_deck`. The pipeline in §10.7 is the only caller.

## 10.7 Parallel deck + companion generation

```python
# generation/pipeline.py — core generator

import asyncio
from deckgen.redis_client import redis
from deckgen.llm.client import generate_deck_with_titles, generate_companions
from deckgen.llm.errors import LLMError  # base class for all LLM exceptions


async def _generate_full(
    game_id: UUID,
    theme: NormalizedTheme,
) -> tuple[GeneratedDeckEnvelope, GeneratedCompanionSet]:
    """Runs deck and companion generation in parallel. Deck cards are
    streamed to the Redis SSE stream as they arrive. Both tasks must
    succeed; either failure cancels the peer and raises."""
    stream_key = f"stream:{game_id}"

    async def _deck_task() -> GeneratedDeckEnvelope:
        final_envelope: GeneratedDeckEnvelope | None = None
        async for event_type, payload in generate_deck_with_titles(theme):
            if event_type == "titles":
                await redis.xadd(stream_key, {
                    "event": "titles",
                    "data": json.dumps({"chapter_titles": payload}),
                })
            elif event_type == "card":
                await redis.xadd(stream_key, {
                    "event": "card",
                    "data": payload.model_dump_json(),
                })
            elif event_type == "done":
                final_envelope = payload
        assert final_envelope is not None, "deck stream ended without 'done'"
        return final_envelope

    async def _companion_task() -> GeneratedCompanionSet:
        return await generate_companions(theme)

    # Parallel execution. If either raises, the other is cancelled.
    try:
        deck, companions = await asyncio.gather(_deck_task(), _companion_task())
    except LLMError:
        raise
    except Exception as e:
        raise LLMGenerationError("pipeline", f"Unexpected: {e}") from e

    return deck, companions
```

**Why `asyncio.gather` over a `TaskGroup`.** `TaskGroup` (Python 3.11+) is structurally nicer but wraps exceptions in `ExceptionGroup`, which complicates the catch sites. `gather` with `return_exceptions=False` (the default) raises the first exception and cancels the peer — exactly the behavior we want for fail-whole.

**Time savings.** Deck generation dominates (~30s typical). Companions (~10s) run concurrently, so the user's perceived wait is bounded by the deck call rather than sum. On a cache-hit path (§10.8), both are skipped entirely.

## 10.8 `run_generation` — the orchestrator

The full background task. This is the longest function in the pipeline; calling `create_game` above schedules this.

```python
# generation/pipeline.py — run_generation

async def run_generation(game_id: UUID) -> None:
    stream_key = f"stream:{game_id}"
    logger = structlog.get_logger().bind(game_id=str(game_id))

    try:
        async with get_async_session() as db:
            game = await db.get_one(Game, game_id)
            theme = _normalize(ThemeInput.model_validate(game.theme_input_json))

            # 1. Default theme fast path
            if is_default_theme(theme):
                deck = _load_default_deck()
                companions = _load_default_companions()
                await _emit_deck_from_fixture(stream_key, deck)
                await _persist_and_complete(db, game, deck, companions, theme)
                return

            # 2. Cache check
            cached = await deck_cache.get(theme, MODEL_HEAVY)
            if cached is not None:
                logger.info("pipeline.cache_hit")
                companions = await generate_companions(theme)  # companions not cached
                await _emit_deck_from_cache(stream_key, cached)
                deck_envelope = _envelope_from_cached_deck(cached)
                await _persist_and_complete(db, game, deck_envelope, companions, theme)
                return

            # 3. Full generation
            logger.info("pipeline.cache_miss")
            deck, companions = await _generate_full(game_id, theme)

            # 4. Sanity checks
            _run_sanity_checks(deck, companions, player_name=game.display_player_name)

            # 5. Persist + cache + complete
            await deck_cache.set(theme, MODEL_HEAVY, _deck_from_envelope(deck))
            await _persist_and_complete(db, game, deck, companions, theme)

    except (LLMTimeoutError, LLMGenerationError,
            LLMBudgetExceededError, LLMProviderUnhealthyError,
            SanityCheckFailed) as e:
        logger.warning("pipeline.failed", error_type=type(e).__name__, error=str(e))
        await _mark_game_failed(game_id, error_code=e.code, message=e.user_message)
        await redis.xadd(stream_key, {
            "event": "error",
            "data": json.dumps({"error_code": e.code, "message": e.user_message}),
        })
    except Exception as e:
        logger.exception("pipeline.unexpected")
        await _mark_game_failed(
            game_id, error_code="internal_error",
            message="An unexpected error occurred. Please try again.",
        )
        await redis.xadd(stream_key, {
            "event": "error",
            "data": json.dumps({"error_code": "internal_error"}),
        })
```

## 10.9 Sanity checks

Between generation completion and persistence, a final pass of quick non-LLM checks. Failures raise `SanityCheckFailed` which the orchestrator catches and surfaces.

```python
# generation/pipeline.py — sanity checks

class SanityCheckFailed(Exception):
    def __init__(self, code: str, user_message: str):
        self.code = code
        self.user_message = user_message

def _run_sanity_checks(
    deck: GeneratedDeckEnvelope,
    companions: GeneratedCompanionSet,
    player_name: str,
) -> None:
    # 1. Chapter titles distinct
    if len({t.strip().lower() for t in deck.chapter_titles}) < len(deck.chapter_titles):
        raise SanityCheckFailed(
            "duplicate_chapter_titles",
            "Generation produced duplicate chapter titles. Please try again.",
        )

    # 2. Companion names distinct (Pydantic already ensures 3 companions)
    comp_names = [c.name.strip().lower() for c in companions.companions]
    if len(set(comp_names)) < 3:
        raise SanityCheckFailed(
            "duplicate_companion_names",
            "Generation produced duplicate companion names. Please try again.",
        )

    # 3. Companion name doesn't collide with player name
    if player_name.strip().lower() in comp_names:
        raise SanityCheckFailed(
            "companion_name_collision",
            "A companion has the same name as you. Please try again or choose a different name.",
        )

    # 4. Deck-level Pydantic validators (unique card names, rarity <= 25%, all card types)
    # are already enforced at envelope construction — this is a final belt-and-braces
    # re-validation in case upstream flow bypassed something.
    _revalidate_deck(deck)
```

**What's intentionally NOT checked here.** Content quality, tone adherence, narrative coherence, theme fit. These are LLM responsibilities. Adding content-quality checks creates retry loops over subjective judgments that can't be automated well.

## 10.10 Persistence

The transactional write that flips the game from `generating` to `ready` and makes it playable.

```python
# generation/pipeline.py — persistence

async def _persist_and_complete(
    db: AsyncSession,
    game: Game,
    deck: GeneratedDeckEnvelope,
    companions: GeneratedCompanionSet,
    theme: NormalizedTheme,
) -> None:
    # Build the human player record
    human = Player(
        id=uuid_v7(),
        name=game.display_player_name,
        player_class=_pick_human_class(game.player_class_preference_hint),
        story_points=0,
        is_human=True,
        avatar="🧙",  # default; frontend can re-theme
        personality=None,
    )

    # Cast companions to Players
    companion_players = [
        Player(
            id=uuid_v7(),
            name=c.name,
            player_class=c.player_class,
            story_points=0,
            is_human=False,
            avatar=c.avatar,
            personality=c.personality,
        )
        for c in companions.companions
    ]

    players = [human, *companion_players]
    card_order = [str(c.id) for c in deck.cards]
    random.shuffle(card_order)

    # Single transactional write
    async with db.begin():
        await db.execute(
            update(Game)
            .where(Game.id == game.id)
            .values(
                status=GameStatus.READY.value,
                phase=GamePhase.ROLL.value,
                theme_summary=deck.theme_summary,
                chapter=1,
                chapter_title=deck.chapter_titles[0],
                round_number=1,
                turn_number=0,
                current_player_index=0,
                deck_json=deck.model_dump(mode="json"),
                players_json=[p.model_dump(mode="json") for p in players],
                card_deck_order_json=card_order,
                discard_pile_json=[],
                chapter_titles_json=deck.chapter_titles,
                pending_dice_json=None,
                updated_at=datetime.now(timezone.utc),
            )
        )

    # Terminal SSE events — companions first (they've been held back), then done
    stream_key = f"stream:{game.id}"
    await redis.xadd(stream_key, {
        "event": "companions",
        "data": companions.model_dump_json(),
    })
    await redis.xadd(stream_key, {
        "event": "done",
        "data": json.dumps({"game_id": str(game.id), "status": "ready"}),
    })
    await redis.expire(stream_key, 3600)  # cleanup after 1h
```

**Ordering matters.** Persist first, then emit SSE `done`. If SSE arrived first and the client tried to `GET /api/games/{id}` the moment it saw `done`, the read might fire before the UPDATE commits. Persist-then-signal avoids that race.

## 10.11 Error-to-user mapping

Complete table of failure modes the pipeline surfaces, what the game row looks like after, and what the client sees.

| Failure | Game row after | SSE terminal event | User-visible message |
|---|---|---|---|
| `LLMTimeoutError` | `status='failed'`, `error_message='timeout'` | `event: error {"error_code":"timeout"}` | "The narrative engine took too long. Try a simpler prompt." |
| `LLMGenerationError` (schema retry exhausted) | `status='failed'`, `error_message='schema'` | `event: error {"error_code":"schema"}` | "The narrative engine couldn't weave your tale. Try a different prompt." |
| `LLMBudgetExceededError` | `status='failed'`, `error_message='budget'` | `event: error {"error_code":"budget"}` | "We've hit today's generation limit. Try again after midnight UTC." |
| `LLMProviderUnhealthyError` | `status='failed'`, `error_message='provider'` | `event: error {"error_code":"provider"}` | "Our narrative engine is temporarily unavailable. Please retry in a minute." |
| `SanityCheckFailed(code)` | `status='failed'`, `error_message=code` | `event: error {"error_code":<code>}` | Context-specific — see §10.9 |
| Uncaught exception | `status='failed'`, `error_message='internal_error'` | `event: error {"error_code":"internal_error"}` | "An unexpected error occurred. Please try again." |

**Retry posture.** Failed games are kept in the database (useful for debugging), marked `status='failed'`, and the frontend shows the "try again" screen rather than auto-retrying. Auto-retry on user-facing failure is dangerous for a cost-bearing call.

## 10.12 Testing strategy

Pipeline tests live in `backend/tests/integration/test_generation_pipeline.py` unless otherwise noted.

**Unit tests (mock_llm):**
- `test_normalize_theme_collapses_whitespace` — input `"  a derelict  ship  "` → normalized `"a derelict ship"`
- `test_normalize_theme_sorts_motifs` — motifs `["ZEBRA", "alpha", "alpha"]` → `["alpha", "zebra"]`
- `test_is_default_theme_empty_prompt` — empty `ThemeInput.prompt` → `True`
- `test_is_default_theme_any_motif_false` — empty prompt but motifs present → `False`
- `test_sanity_check_rejects_duplicate_chapter_titles`
- `test_sanity_check_rejects_player_companion_name_collision`

**Integration tests (mock_llm + real Redis + real Postgres):**
- `test_cache_miss_generates_and_writes_cache` — first run for a novel theme triggers LLM calls, writes cache, persists game
- `test_cache_hit_skips_deck_generation` — second run with same theme uses cached deck, still calls companions (not cached), completes in <2s
- `test_default_theme_fast_path` — empty prompt → no LLM calls → game ready with fixture content
- `test_sse_stream_receives_cards_during_generation` — subscribe to SSE, generate, assert cards arrive before `done`
- `test_deck_failure_cancels_companion_task` — mock deck to raise after 1s, assert companion task is cancelled cleanly, game marked failed
- `test_companion_failure_cancels_deck_task` — opposite direction
- `test_budget_breaker_short_circuits` — open the budget breaker in Redis, assert pipeline raises without calling LLM

**Real-LLM smoke (opt-in, gated on `RUN_LLM_TESTS=1`):**
- `test_end_to_end_fantasy_prompt` — "Eldermere" prompt → full generation → game in `ready` state with populated deck and companions
- `test_end_to_end_sci_fi_prompt` — "A derelict starship" → same
- Costs ~$0.50 per run. CI-nightly optional.

**What's NOT tested:**
- Content quality, thematic adherence, narrative coherence — human review during prompt iteration
- Provider equivalence (same prompt on OpenAI vs. Anthropic produces comparable decks) — manual spot-check during model switches


