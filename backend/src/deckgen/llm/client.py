"""LLM client — the single chokepoint for all LLM calls in DeckGen RPG.

Public surface (four functions only):
  generate_deck(theme)                  -> AsyncGenerator[GeneratedCard]
  generate_companions(theme)            -> GeneratedCompanionSet
  generate_turn_narrative(...)          -> str
  generate_victory_narrative(...)       -> str

No other module imports litellm or instructor.
"""

import asyncio
import os
from typing import AsyncGenerator

import instructor
from litellm import acompletion
from pydantic import BaseModel, Field

from deckgen.config import settings

# LiteLLM reads OPENAI_API_KEY from the environment; map our config key to it.
if settings.llm_api_key and settings.llm_api_key != "sk-placeholder":
    os.environ.setdefault("OPENAI_API_KEY", settings.llm_api_key)
from deckgen.llm import prompts
from deckgen.llm.breakers import check_breakers, record_llm_failure
from deckgen.llm.cost import _call_context
from deckgen.llm.errors import LLMGenerationError, LLMTimeoutError
from deckgen.schemas.card import GeneratedCard, GeneratedDeck, GeneratedDeckEnvelope
from deckgen.schemas.companion import GeneratedCompanionSet
from deckgen.schemas.game import GameState, Player, StoryOutcome, TurnEvent
from deckgen.schemas.theme import NormalizedTheme

# ---------------------------------------------------------------------------
# Instructor clients — one per model tier (conceptually distinct, see §9.3)
# ---------------------------------------------------------------------------
_heavy = instructor.from_litellm(acompletion)
_light = instructor.from_litellm(acompletion)

MODEL_HEAVY: str = settings.llm_model_heavy   # e.g. "openai/gpt-4o"
MODEL_LIGHT: str = settings.llm_model_light   # e.g. "openai/gpt-4o-mini"


# ---------------------------------------------------------------------------
# Internal schemas
# ---------------------------------------------------------------------------

class _NarrativeResult(BaseModel):
    """Thin wrapper so Instructor has a typed target for prose-only responses."""
    narrative: str = Field(..., min_length=80, max_length=1400)


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------

async def generate_deck(theme: NormalizedTheme) -> AsyncGenerator[GeneratedCard, None]:
    """Stream cards as they are generated. Yields validated GeneratedCard
    instances one at a time. Completes when the full deck is ready.

    Also assembles and caches a GeneratedDeck after the stream finishes.
    """
    # Cache check — bypassed via env flag in dev
    if not settings.llm_cache_bypass:
        from deckgen.generation.cache import get as cache_get, set as cache_set
        cached = await cache_get(theme, MODEL_HEAVY)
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
                max_retries=settings.llm_max_retries,
            )
            # Wrap the entire stream in a timeout
            async def _consume():
                async for card in await stream:
                    accumulated.append(card)
                    yield card

            try:
                async for card in asyncio.timeout(settings.llm_timeout_deck_s, _consume()):
                    yield card
            except TimeoutError as e:
                raise LLMTimeoutError("deck_generation", settings.llm_timeout_deck_s) from e

            ctx.record()

    except LLMTimeoutError:
        raise
    except instructor.exceptions.InstructorRetryException as e:
        await record_llm_failure()
        raise LLMGenerationError(
            "deck_generation",
            f"Schema validation failed after {settings.llm_max_retries} retries: {e}",
        ) from e

    # Assemble and cache the full deck after streaming completes
    if accumulated:
        deck = GeneratedDeck(
            theme_summary=theme.prompt[:200],
            chapter_titles=_infer_chapter_titles(accumulated),
            cards=accumulated,
        )
        if not settings.llm_cache_bypass:
            from deckgen.generation.cache import set as cache_set
            await cache_set(theme, MODEL_HEAVY, deck)


async def generate_deck_with_titles(
    theme: NormalizedTheme,
) -> AsyncGenerator[tuple[str, object], None]:
    """Stream deck generation events. Yields:
        ('titles', list[str])              — once, when chapter_titles fills in
        ('card',   GeneratedCard)          — once per completed card
        ('done',   GeneratedDeckEnvelope)  — once at end, fully validated
    Supersedes generate_deck (§10.6).
    """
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
                max_retries=settings.llm_max_retries,
            )
            partial: GeneratedDeckEnvelope | None = None
            try:
                async for partial in asyncio.timeout(
                    settings.llm_timeout_deck_s,
                    stream,
                ):
                    if not emitted_titles and len(partial.chapter_titles or []) >= 3:
                        yield ("titles", list(partial.chapter_titles))
                        emitted_titles = True
                    cards_so_far = partial.cards or []
                    while len(cards_so_far) > emitted_cards:
                        card = cards_so_far[emitted_cards]
                        if _card_appears_complete(card):
                            yield ("card", card)
                            emitted_cards += 1
                        else:
                            break
            except TimeoutError as e:
                raise LLMTimeoutError("deck_generation", settings.llm_timeout_deck_s) from e

            if partial is None:
                raise LLMGenerationError("deck_generation", "Stream ended with no output")

            final = GeneratedDeckEnvelope.model_validate(partial.model_dump())
            ctx.record(partial)
            yield ("done", final)

    except LLMTimeoutError:
        raise
    except instructor.exceptions.InstructorRetryException as e:
        await record_llm_failure()
        raise LLMGenerationError("deck_generation", str(e)) from e


async def generate_companions(theme: NormalizedTheme) -> GeneratedCompanionSet:
    """Generate exactly three themed companions. Single-shot, non-streaming."""
    await check_breakers()

    system_prompt = prompts.render("companion_generation", theme=theme)

    try:
        async with _call_context("companion_generation", model=MODEL_HEAVY) as ctx:
            result = await asyncio.wait_for(
                _heavy.chat.completions.create(
                    model=MODEL_HEAVY,
                    response_model=GeneratedCompanionSet,
                    messages=[{"role": "user", "content": system_prompt}],
                    max_retries=settings.llm_max_retries,
                ),
                timeout=settings.llm_timeout_companion_s,
            )
            ctx.record(result)
            return result
    except asyncio.TimeoutError as e:
        raise LLMTimeoutError("companion_generation", settings.llm_timeout_companion_s) from e
    except instructor.exceptions.InstructorRetryException as e:
        await record_llm_failure()
        raise LLMGenerationError("companion_generation", str(e)) from e


async def generate_turn_narrative(
    player: Player,
    card: GeneratedCard,
    outcome: StoryOutcome,
    chapter_title: str,
    recent_events: list[TurnEvent],
) -> str:
    """Generate per-turn narrative prose. Returns a single string, 2-4 paragraphs."""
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
                    max_retries=settings.llm_max_retries,
                ),
                timeout=settings.llm_timeout_narrative_s,
            )
            ctx.record(result)
            return result.narrative
    except asyncio.TimeoutError as e:
        raise LLMTimeoutError("turn_narrative", settings.llm_timeout_narrative_s) from e
    except instructor.exceptions.InstructorRetryException as e:
        await record_llm_failure()
        raise LLMGenerationError("turn_narrative", str(e)) from e


async def generate_victory_narrative(
    winner: Player,
    final_state: GameState,
) -> str:
    """Generate the closing chapter text when a player hits 50 SP."""
    await check_breakers()

    system_prompt = prompts.render(
        "victory_narrative",
        winner_name=winner.name,
        winner_class=winner.player_class.value,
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
                    max_retries=settings.llm_max_retries,
                ),
                timeout=settings.llm_timeout_victory_s,
            )
            ctx.record(result)
            return result.narrative
    except asyncio.TimeoutError as e:
        raise LLMTimeoutError("victory_narrative", settings.llm_timeout_victory_s) from e
    except instructor.exceptions.InstructorRetryException as e:
        await record_llm_failure()
        raise LLMGenerationError("victory_narrative", str(e)) from e


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _summarize_recent(events: list[TurnEvent], max_events: int) -> str:
    """Compact textual summary of recent events for inclusion in a narrative prompt."""
    tail = events[-max_events:] if events else []
    return "\n".join(
        f"- {e.player_name} ({e.player_class.value}): {e.outcome.consequence}"
        for e in tail
    ) or "The story has not yet begun."


def _infer_chapter_titles(cards: list[GeneratedCard]) -> list[str]:
    """Provisional fallback — produces a usable deck if titles are omitted.
    The full generation pipeline (R06) passes titles from the LLM envelope.
    """
    return ["The Beginning", "The Quest", "The Reckoning"]
