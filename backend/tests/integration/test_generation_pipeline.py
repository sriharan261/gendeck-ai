"""Integration tests for the generation pipeline (§10.12, §15.3).

Tests use real Postgres + Redis containers. LLM calls are always mocked.
"""

import json
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deckgen.generation.pipeline import (
    SanityCheckFailed,
    _normalize,
    is_default_theme,
    run_generation,
)
from deckgen.models.game import Game
from deckgen.schemas.game import GameStatus
from deckgen.schemas.theme import ThemeInput


_FIXTURE_DIR = Path(__file__).parent.parent.parent / "fixtures"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_fixture_deck():
    from deckgen.schemas.card import GeneratedDeck
    from deckgen.schemas.ids import uuid_v7
    deck = GeneratedDeck.model_validate(
        json.loads((_FIXTURE_DIR / "default_deck.json").read_text())
    )
    deck.id = uuid_v7()
    for card in deck.cards:
        card.id = uuid_v7()
    return deck


def _load_fixture_companions():
    from deckgen.schemas.companion import GeneratedCompanionSet
    return GeneratedCompanionSet.model_validate(
        json.loads((_FIXTURE_DIR / "default_companions.json").read_text())
    )


async def _insert_game(db: AsyncSession, user_id, theme_input: dict, player_name="Hero") -> Game:
    from deckgen.models.game import Game
    from deckgen.schemas.game import GamePhase, GameStatus
    from deckgen.schemas.ids import uuid_v7

    game = Game(
        id=uuid_v7(),
        owner_user_id=user_id,
        status=GameStatus.GENERATING.value,
        phase=GamePhase.ROLL.value,
        theme_prompt=theme_input.get("prompt", ""),
        theme_summary="",
        theme_input_json=theme_input,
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
    await db.commit()
    return game


# ---------------------------------------------------------------------------
# Default-theme fast path
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_default_theme_fast_path(db: AsyncSession, redis_client, test_user):
    """Empty prompt → fixture loaded, no LLM calls, game transitions to ready."""
    game = await _insert_game(db, test_user.id, {"prompt": "", "motifs": []})

    # run_generation opens its own session, so we need AsyncSessionLocal patched
    # to return a session connected to our test DB.
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from deckgen.db import AsyncSessionLocal

    # Patch Redis singleton to use our test redis client
    import deckgen.redis_client as redis_module
    original_redis = redis_module._redis
    redis_module._redis = redis_client

    try:
        await run_generation(game.id)
    finally:
        redis_module._redis = original_redis

    # Game should now be in 'ready' state
    await db.refresh(game)
    assert game.status == GameStatus.READY.value
    assert game.deck_json  # non-empty
    assert game.players_json  # has players


@pytest.mark.asyncio
async def test_default_theme_sse_stream_receives_events(db: AsyncSession, redis_client, test_user):
    """Default theme should emit titles + card events to Redis stream."""
    game = await _insert_game(db, test_user.id, {"prompt": "", "motifs": []})
    stream_key = f"stream:{game.id}"

    import deckgen.redis_client as redis_module
    original_redis = redis_module._redis
    redis_module._redis = redis_client

    try:
        await run_generation(game.id)
    finally:
        redis_module._redis = original_redis

    # Read all events from the Redis stream
    events = await redis_client.xrange(stream_key, "-", "+")
    event_types = [e[1].get("event") for e in events]
    assert "titles" in event_types
    assert "card" in event_types
    assert "done" in event_types


# ---------------------------------------------------------------------------
# is_default_theme
# ---------------------------------------------------------------------------

def test_is_default_theme_empty_prompt():
    theme = _normalize(ThemeInput.model_construct(prompt="", motifs=[], setting=None, tone=None))
    assert is_default_theme(theme) is True


def test_is_default_theme_any_motif_false():
    theme = _normalize(ThemeInput.model_construct(
        prompt="", motifs=["dragons"], setting=None, tone=None
    ))
    assert is_default_theme(theme) is False


def test_normalize_theme_collapses_whitespace():
    theme = _normalize(ThemeInput.model_construct(
        prompt="  a derelict  ship  ", motifs=[], setting=None, tone=None
    ))
    assert theme.prompt == "a derelict ship"


def test_normalize_theme_sorts_motifs():
    theme = _normalize(ThemeInput.model_construct(
        prompt="test", motifs=["ZEBRA", "alpha", "alpha"], setting=None, tone=None
    ))
    assert theme.motifs == ["alpha", "zebra"]
