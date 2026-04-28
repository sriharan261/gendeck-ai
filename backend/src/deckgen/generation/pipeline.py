"""Generation pipeline — orchestrates theme normalization, LLM calls, sanity
checks, and persistence.

The only file that imports both llm/* (for generation) and models/* (for
persistence). Everything else sits cleanly on one side of that line.

Public surface: create_game, run_generation, is_default_theme.
"""

import asyncio
import json
import random
import uuid as _uuid
from datetime import datetime, timezone
from pathlib import Path

import structlog
from sqlalchemy import update

from deckgen.db import AsyncSessionLocal
from deckgen.generation import cache as deck_cache
from deckgen.llm import client as llm_client
from deckgen.llm.client import MODEL_HEAVY
from deckgen.llm.errors import (
    LLMBudgetExceededError,
    LLMGenerationError,
    LLMProviderUnhealthyError,
    LLMTimeoutError,
)
from deckgen.models.game import Game
from deckgen.redis_client import get_redis
from deckgen.schemas.card import GeneratedDeck, GeneratedDeckEnvelope
from deckgen.schemas.companion import GeneratedCompanionSet
from deckgen.schemas.game import GamePhase, GameStatus, Player, PlayerClass
from deckgen.schemas.ids import uuid_v7
from deckgen.schemas.theme import NormalizedTheme, ThemeInput

_FIXTURE_DIR = Path(__file__).parent.parent.parent.parent / "fixtures"

# Human-readable error table for each LLM exception type
_LLM_ERROR_MAP: dict[type, tuple[str, str]] = {
    LLMTimeoutError: (
        "timeout",
        "The narrative engine took too long. Try a simpler prompt.",
    ),
    LLMGenerationError: (
        "schema",
        "The narrative engine couldn't weave your tale. Try a different prompt.",
    ),
    LLMBudgetExceededError: (
        "budget",
        "We've hit today's generation limit. Try again after midnight UTC.",
    ),
    LLMProviderUnhealthyError: (
        "provider",
        "Our narrative engine is temporarily unavailable. Please retry in a minute.",
    ),
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

class SanityCheckFailed(Exception):
    def __init__(self, code: str, user_message: str) -> None:
        self.code = code
        self.user_message = user_message
        super().__init__(user_message)


def is_default_theme(theme: NormalizedTheme) -> bool:
    """True if the theme should use the committed default-deck fixture
    instead of calling the LLM."""
    return theme.prompt == "" and not theme.motifs and theme.setting is None


async def create_game(
    theme_input: ThemeInput,
    user_id: _uuid.UUID,
    player_name: str,
) -> _uuid.UUID:
    """Insert a game row in `generating` status. Returns game_id for the
    202 response; background generation is scheduled by the caller."""
    game_id = uuid_v7()
    async with AsyncSessionLocal() as db:
        async with db.begin():
            game = Game(
                id=game_id,
                owner_user_id=user_id,
                status=GameStatus.GENERATING.value,
                phase=GamePhase.ROLL.value,
                theme_prompt=theme_input.prompt,
                theme_summary="",
                theme_input_json=theme_input.model_dump(mode="json"),
                player_name=player_name,
                chapter=1,
                chapter_title="",
                round_number=1,
                turn_number=0,
                current_player_index=0,
                deck_json={},
                players_json=[],
                card_deck_order_json=[],
                discard_pile_json=[],
                chapter_titles_json=[],
            )
            db.add(game)
    return game_id


async def run_generation(game_id: _uuid.UUID) -> None:
    """Background task entry point. Never raises — all failures are written
    to the game row and SSE stream."""
    stream_key = f"stream:{game_id}"
    logger = structlog.get_logger().bind(game_id=str(game_id))

    try:
        async with AsyncSessionLocal() as db:
            game = await db.get(Game, game_id)
            if game is None:
                logger.error("pipeline.game_not_found")
                return

            theme_input = ThemeInput.model_validate(game.theme_input_json)
            theme = _normalize(theme_input)

            # 1. Default theme fast path — no LLM calls
            if is_default_theme(theme):
                logger.info("pipeline.default_theme")
                deck = _load_default_deck()
                companions = _load_default_companions()
                await _emit_deck_from_fixture(stream_key, deck)
                envelope = _envelope_from_deck(deck)
                await _persist_and_complete(db, game, envelope, companions, theme)
                return

            # 2. Cache hit — skip deck generation, still generate companions
            cached = await deck_cache.get(theme, MODEL_HEAVY)
            if cached is not None:
                logger.info("pipeline.cache_hit")
                companions = await llm_client.generate_companions(theme)
                await _emit_deck_from_fixture(stream_key, cached)
                envelope = _envelope_from_deck(cached)
                await _persist_and_complete(db, game, envelope, companions, theme)
                return

            # 3. Full generation (deck + companions in parallel)
            logger.info("pipeline.cache_miss")
            envelope, companions = await _generate_full(game_id, theme)

            # 4. Sanity checks
            _run_sanity_checks(envelope, companions, player_name=game.player_name)

            # 5. Cache the full deck for future hits
            full_deck = _deck_from_envelope(envelope, theme)
            await deck_cache.set(theme, MODEL_HEAVY, full_deck)

            # 6. Persist and emit terminal SSE events
            await _persist_and_complete(db, game, envelope, companions, theme)

    except SanityCheckFailed as e:
        logger.warning("pipeline.failed", error_type="SanityCheckFailed", error=str(e))
        await _handle_pipeline_failure(game_id, stream_key, e.code, e.user_message)
    except (LLMTimeoutError, LLMGenerationError,
            LLMBudgetExceededError, LLMProviderUnhealthyError) as e:
        code, message = _LLM_ERROR_MAP.get(type(e), ("llm_error", str(e)))
        logger.warning("pipeline.failed", error_type=type(e).__name__, error=str(e))
        await _handle_pipeline_failure(game_id, stream_key, code, message)
    except Exception:
        logger.exception("pipeline.unexpected")
        await _handle_pipeline_failure(
            game_id, stream_key,
            "internal_error",
            "An unexpected error occurred. Please try again.",
        )


# ---------------------------------------------------------------------------
# Private helpers — theme
# ---------------------------------------------------------------------------

def _normalize(theme_input: ThemeInput) -> NormalizedTheme:
    """Collapse whitespace and canonicalize motifs. See §10.4 for rationale."""
    prompt = " ".join(theme_input.prompt.split()).strip()
    motifs = sorted({m.strip().lower() for m in theme_input.motifs if m.strip()})
    setting = theme_input.setting.strip() if theme_input.setting else None
    return NormalizedTheme(
        prompt=prompt,
        tone=theme_input.tone,
        motifs=motifs,
        setting=setting,
    )


# ---------------------------------------------------------------------------
# Private helpers — fixtures
# ---------------------------------------------------------------------------

def _load_default_deck() -> GeneratedDeck:
    raw = (_FIXTURE_DIR / "default_deck.json").read_text(encoding="utf-8")
    deck = GeneratedDeck.model_validate(json.loads(raw))
    # Reissue IDs so concurrent games don't share card UUIDs
    deck.id = uuid_v7()
    for card in deck.cards:
        card.id = uuid_v7()
    return deck


def _load_default_companions() -> GeneratedCompanionSet:
    raw = (_FIXTURE_DIR / "default_companions.json").read_text(encoding="utf-8")
    return GeneratedCompanionSet.model_validate(json.loads(raw))


# ---------------------------------------------------------------------------
# Private helpers — type conversions
# ---------------------------------------------------------------------------

def _envelope_from_deck(deck: GeneratedDeck) -> GeneratedDeckEnvelope:
    """Wrap a GeneratedDeck in the envelope type the pipeline uses internally."""
    return GeneratedDeckEnvelope(
        chapter_titles=list(deck.chapter_titles),
        cards=list(deck.cards),
        theme_summary=deck.theme_summary,
    )


def _deck_from_envelope(
    envelope: GeneratedDeckEnvelope,
    theme: NormalizedTheme | None = None,
) -> GeneratedDeck:
    """Build a cacheable GeneratedDeck from a streaming envelope."""
    summary = envelope.theme_summary
    if len(summary) < 10:
        # Fallback: use theme prompt or a generic string
        summary = (theme.prompt[:200] if theme and theme.prompt else "A generated adventure")
        if len(summary) < 10:
            summary = "A generated adventure deck"
    return GeneratedDeck(
        id=uuid_v7(),
        theme_summary=summary,
        chapter_titles=list(envelope.chapter_titles),
        cards=list(envelope.cards),
    )


# ---------------------------------------------------------------------------
# Private helpers — LLM generation
# ---------------------------------------------------------------------------

async def _generate_full(
    game_id: _uuid.UUID,
    theme: NormalizedTheme,
) -> tuple[GeneratedDeckEnvelope, GeneratedCompanionSet]:
    """Parallel deck + companion generation. Deck cards are streamed to
    the Redis SSE stream as they arrive. Both tasks must succeed."""
    stream_key = f"stream:{game_id}"
    redis = get_redis()

    async def _deck_task() -> GeneratedDeckEnvelope:
        final_envelope: GeneratedDeckEnvelope | None = None
        async for event_type, payload in llm_client.generate_deck_with_titles(theme):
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
        if final_envelope is None:
            raise LLMGenerationError("pipeline", "Deck stream ended without 'done' event")
        return final_envelope

    async def _companion_task() -> GeneratedCompanionSet:
        return await llm_client.generate_companions(theme)

    try:
        deck, companions = await asyncio.gather(_deck_task(), _companion_task())
    except (LLMTimeoutError, LLMGenerationError,
            LLMBudgetExceededError, LLMProviderUnhealthyError):
        raise
    except Exception as e:
        raise LLMGenerationError("pipeline", f"Unexpected error: {e}") from e

    return deck, companions


async def _emit_deck_from_fixture(stream_key: str, deck: GeneratedDeck) -> None:
    """Replay a fixture/cached deck as SSE events (titles then cards)."""
    redis = get_redis()
    await redis.xadd(stream_key, {
        "event": "titles",
        "data": json.dumps({"chapter_titles": deck.chapter_titles}),
    })
    for card in deck.cards:
        await redis.xadd(stream_key, {
            "event": "card",
            "data": card.model_dump_json(),
        })


# ---------------------------------------------------------------------------
# Private helpers — sanity checks
# ---------------------------------------------------------------------------

def _run_sanity_checks(
    deck: GeneratedDeckEnvelope,
    companions: GeneratedCompanionSet,
    player_name: str,
) -> None:
    # 1. Chapter titles must be distinct
    titles = [t.strip().lower() for t in deck.chapter_titles]
    if len(set(titles)) < len(titles):
        raise SanityCheckFailed(
            "duplicate_chapter_titles",
            "Generation produced duplicate chapter titles. Please try again.",
        )

    # 2. Companion names must be distinct
    comp_names = [c.name.strip().lower() for c in companions.companions]
    if len(set(comp_names)) < 3:
        raise SanityCheckFailed(
            "duplicate_companion_names",
            "Generation produced duplicate companion names. Please try again.",
        )

    # 3. No companion name may collide with the player name
    if player_name.strip().lower() in comp_names:
        raise SanityCheckFailed(
            "companion_name_collision",
            "A companion has the same name as you. Please try again or choose a different name.",
        )

    # 4. Belt-and-braces re-validation of the deck envelope
    _revalidate_deck(deck)


def _revalidate_deck(deck: GeneratedDeckEnvelope) -> None:
    try:
        GeneratedDeckEnvelope.model_validate(deck.model_dump())
    except Exception as e:
        raise SanityCheckFailed(
            "deck_validation",
            f"Deck failed final validation. Please try again.",
        ) from e


# ---------------------------------------------------------------------------
# Private helpers — persistence
# ---------------------------------------------------------------------------

async def _persist_and_complete(
    db,
    game: Game,
    deck: GeneratedDeckEnvelope,
    companions: GeneratedCompanionSet,
    theme: NormalizedTheme,
) -> None:
    """Single transactional write that flips the game to `ready`.
    Emits terminal SSE events after the commit."""
    redis = get_redis()

    human = Player(
        id=uuid_v7(),
        name=game.player_name,
        player_class=companions.suggested_human_class,
        story_points=0,
        is_human=True,
        avatar="🧙",
        personality=None,
    )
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

    full_deck = _deck_from_envelope(deck, theme)
    card_order = [str(c.id) for c in deck.cards]
    random.shuffle(card_order)

    chapter_titles = list(deck.chapter_titles)
    first_title = chapter_titles[0] if chapter_titles else ""

    # Persist — commit before emitting SSE to avoid client/DB race
    await db.execute(
        update(Game)
        .where(Game.id == game.id)
        .values(
            status=GameStatus.READY.value,
            phase=GamePhase.ROLL.value,
            theme_summary=deck.theme_summary or theme.prompt[:200],
            chapter=1,
            chapter_title=first_title,
            round_number=1,
            turn_number=0,
            current_player_index=0,
            deck_json=full_deck.model_dump(mode="json"),
            players_json=[p.model_dump(mode="json") for p in players],
            card_deck_order_json=card_order,
            discard_pile_json=[],
            chapter_titles_json=chapter_titles,
            pending_dice_json=None,
            updated_at=datetime.now(timezone.utc),
        )
    )
    await db.commit()

    # Terminal SSE — companions held back until now, then done
    stream_key = f"stream:{game.id}"
    await redis.xadd(stream_key, {
        "event": "companions",
        "data": companions.model_dump_json(),
    })
    await redis.xadd(stream_key, {
        "event": "done",
        "data": json.dumps({"game_id": str(game.id), "status": "ready"}),
    })
    await redis.expire(stream_key, 3600)


async def _mark_game_failed(
    game_id: _uuid.UUID,
    error_code: str,
    message: str,
) -> None:
    try:
        async with AsyncSessionLocal() as db:
            async with db.begin():
                await db.execute(
                    update(Game)
                    .where(Game.id == game_id)
                    .values(
                        status=GameStatus.FAILED.value,
                        error_message=error_code,
                        updated_at=datetime.now(timezone.utc),
                    )
                )
    except Exception:
        structlog.get_logger().exception(
            "pipeline.mark_failed_error", game_id=str(game_id)
        )


async def _handle_pipeline_failure(
    game_id: _uuid.UUID,
    stream_key: str,
    error_code: str,
    message: str,
) -> None:
    await _mark_game_failed(game_id, error_code, message)
    try:
        redis = get_redis()
        await redis.xadd(stream_key, {
            "event": "error",
            "data": json.dumps({"error_code": error_code, "message": message}),
        })
    except Exception:
        structlog.get_logger().exception(
            "pipeline.sse_emit_error", game_id=str(game_id)
        )


# ---------------------------------------------------------------------------
# Private helpers — misc
# ---------------------------------------------------------------------------

def _pick_human_class(preference: str | None) -> PlayerClass:
    """Map an optional class preference string to PlayerClass.
    Falls back to WARRIOR if unset or unrecognised."""
    if preference:
        try:
            return PlayerClass(preference.lower())
        except ValueError:
            pass
    return PlayerClass.WARRIOR
