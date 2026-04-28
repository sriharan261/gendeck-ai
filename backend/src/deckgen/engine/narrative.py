"""LLM seams for the game engine.

Three call sites only:
  generate_for_human   — per-turn narrative prose (light model)
  generate_ai_round_reactions — batched one-liner reactions for all AI turns (light model)
  generate_victory     — closing chapter narrative on win (heavy model)

AI reactions degrade gracefully on failure; the other two propagate errors.
"""

import asyncio

import structlog
from pydantic import BaseModel, Field, field_validator

from deckgen.config import settings
from deckgen.llm import client as llm_client
from deckgen.llm import prompts
from deckgen.llm.errors import LLMError
from deckgen.schemas.game import GameState, Player, TurnEvent
from deckgen.schemas.card import GeneratedCard, StoryOutcome

logger = structlog.get_logger()


class AIRoundReactions(BaseModel):
    """Exactly one reaction string per AI event passed in, in order."""
    reactions: list[str] = Field(..., min_length=1, max_length=3)

    @field_validator("reactions")
    @classmethod
    def each_reaction_bounded(cls, v: list[str]) -> list[str]:
        for r in v:
            if not (15 <= len(r) <= 280):
                raise ValueError(f"Reaction length out of bounds: {len(r)}")
        return v


async def generate_for_human(
    player: Player,
    card: GeneratedCard,
    outcome: StoryOutcome,
    chapter_title: str,
    recent_events: list[TurnEvent],
) -> str:
    """Generate per-turn narrative prose for the human player."""
    return await llm_client.generate_turn_narrative(
        player=player,
        card=card,
        outcome=outcome,
        chapter_title=chapter_title,
        recent_events=recent_events,
    )


async def generate_ai_round_reactions(
    human_event: TurnEvent,
    ai_events: list[TurnEvent],
    state: GameState,
) -> list[str]:
    """One LLM call produces N in-character reaction lines (one per AI event).
    Degrades gracefully on failure — returns each card's consequence string
    rather than crashing the game mid-play."""
    try:
        async with llm_client._call_context("ai_round_reactions", model=llm_client.MODEL_LIGHT) as ctx:
            result = await asyncio.wait_for(
                llm_client._light.chat.completions.create(
                    model=llm_client.MODEL_LIGHT,
                    response_model=AIRoundReactions,
                    messages=[{
                        "role": "user",
                        "content": prompts.render(
                            "ai_round_reactions",
                            human_event=human_event,
                            ai_events=ai_events,
                            chapter_title=state.chapter_title,
                        ),
                    }],
                    max_retries=settings.llm_max_retries,
                ),
                timeout=settings.llm_timeout_narrative_s,
            )
            ctx.record(result)
        if len(result.reactions) != len(ai_events):
            raise ValueError("reaction count mismatch")
        return result.reactions
    except (asyncio.TimeoutError, LLMError, ValueError) as e:
        logger.warning("ai_reactions.fallback", error=str(e))
        return [ev.outcome.consequence for ev in ai_events]


async def generate_victory(winner: Player, final_state: GameState) -> str:
    """Generate the closing chapter text when a player hits 50 SP."""
    return await llm_client.generate_victory_narrative(
        winner=winner,
        final_state=final_state,
    )
