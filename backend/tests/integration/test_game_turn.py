"""Integration tests for roll-dice and end-turn endpoints (§11, §15.3).

Uses real Postgres + Redis containers. LLM narrative calls are mocked.
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from deckgen.models.game import Game
from deckgen.models.user import User
from deckgen.schemas.game import GamePhase, GameStatus
from deckgen.schemas.ids import uuid_v7

_FIXTURE_DIR = Path(__file__).parent.parent.parent / "fixtures"


# ---------------------------------------------------------------------------
# Fixtures — a pre-populated ACTIVE game row
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def active_game(db: AsyncSession, test_user: User) -> Game:
    """Insert a fully-populated active game row that the engine can operate on."""
    deck_raw = json.loads((_FIXTURE_DIR / "default_deck.json").read_text())
    companions_raw = json.loads((_FIXTURE_DIR / "default_companions.json").read_text())

    from deckgen.schemas.card import GeneratedDeck
    from deckgen.schemas.companion import GeneratedCompanionSet
    from deckgen.schemas.game import Player, PlayerClass

    deck = GeneratedDeck.model_validate(deck_raw)
    deck.id = uuid_v7()
    for card in deck.cards:
        card.id = uuid_v7()

    companion_set = GeneratedCompanionSet.model_validate(companions_raw)
    human = Player(
        id=uuid_v7(), name="Hero", player_class=PlayerClass.WARRIOR,
        story_points=0, is_human=True, avatar="🧙",
    )
    ai_players = [
        Player(
            id=uuid_v7(), name=c.name, player_class=c.player_class,
            story_points=0, is_human=False, avatar=c.avatar, personality=c.personality,
        )
        for c in companion_set.companions
    ]
    players = [human, *ai_players]
    card_order = [str(c.id) for c in deck.cards]

    game = Game(
        id=uuid_v7(),
        owner_user_id=test_user.id,
        status=GameStatus.ACTIVE.value,
        phase=GamePhase.ROLL.value,
        theme_prompt="Test adventure",
        theme_summary="Test adventure summary",
        theme_input_json={"prompt": "Test adventure", "motifs": []},
        player_name="Hero",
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
    )
    db.add(game)
    await db.commit()
    return game


# ---------------------------------------------------------------------------
# Helper — authenticate the test client as test_user
# ---------------------------------------------------------------------------

async def _auth_client(client: AsyncClient, db: AsyncSession, test_user: User) -> None:
    """Give the test client an authenticated session for test_user.
    We do this by directly creating a session and injecting the cookie."""
    from deckgen.auth import session as session_store
    sid = await session_store.create_session(
        user_id=test_user.id, kind="authenticated", ip="127.0.0.1", user_agent="test"
    )
    from deckgen.config import settings
    client.cookies.set(settings.session_cookie_name, sid)


# ---------------------------------------------------------------------------
# POST /api/games/{id}/roll-dice
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_roll_dice_returns_200_with_dice_result(
    client: AsyncClient, db: AsyncSession, active_game: Game, test_user: User
):
    await _auth_client(client, db, test_user)
    resp = await client.post(f"/api/games/{active_game.id}/roll-dice")
    assert resp.status_code == 200
    body = resp.json()
    assert "dice_roll" in body
    assert 1 <= body["dice_roll"]["value"] <= 6
    assert body["phase"] == "card"


@pytest.mark.asyncio
async def test_roll_dice_wrong_phase_returns_409(
    client: AsyncClient, db: AsyncSession, active_game: Game, test_user: User
):
    await _auth_client(client, db, test_user)
    # Roll once to move to CARD phase
    await client.post(f"/api/games/{active_game.id}/roll-dice")
    # Rolling again in CARD phase should fail
    resp = await client.post(f"/api/games/{active_game.id}/roll-dice")
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_roll_dice_unknown_game_returns_404(
    client: AsyncClient, db: AsyncSession, test_user: User
):
    await _auth_client(client, db, test_user)
    resp = await client.post(f"/api/games/{uuid_v7()}/roll-dice")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# POST /api/games/{id}/end-turn
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_end_turn_happy_path(
    client: AsyncClient, db: AsyncSession, active_game: Game, test_user: User
):
    await _auth_client(client, db, test_user)

    # Mock narrative generation so the test doesn't need LLM
    with patch(
        "deckgen.engine.narrative.generate_turn_narrative",
        new=AsyncMock(return_value="A thrilling moment unfolds."),
    ), patch(
        "deckgen.engine.narrative.generate_victory_narrative",
        new=AsyncMock(return_value="Victory!"),
    ), patch(
        "deckgen.engine.ai_turn.run_ai_round",
        new=AsyncMock(return_value=[]),
    ):
        # Roll dice first
        await client.post(f"/api/games/{active_game.id}/roll-dice")
        # End turn
        resp = await client.post(f"/api/games/{active_game.id}/end-turn")

    assert resp.status_code == 200
    body = resp.json()
    assert "human_event" in body
    assert "game_state" in body


@pytest.mark.asyncio
async def test_end_turn_without_roll_returns_409(
    client: AsyncClient, db: AsyncSession, active_game: Game, test_user: User
):
    await _auth_client(client, db, test_user)
    # Move to CARD phase manually by patching state
    active_game.phase = GamePhase.CARD.value
    await db.commit()
    # End turn without a pending dice roll → should 409
    resp = await client.post(f"/api/games/{active_game.id}/end-turn")
    assert resp.status_code == 409


# ---------------------------------------------------------------------------
# GET /api/games/{id}
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_game_returns_state(
    client: AsyncClient, db: AsyncSession, active_game: Game, test_user: User
):
    await _auth_client(client, db, test_user)
    resp = await client.get(f"/api/games/{active_game.id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == str(active_game.id)
    assert "players" in body
    assert "phase" in body


@pytest.mark.asyncio
async def test_get_game_different_user_returns_404(
    client: AsyncClient, db: AsyncSession, active_game: Game, guest_user: User
):
    """Other users cannot see another user's game (404 not 403 — enumeration defense)."""
    from deckgen.auth import session as session_store
    from deckgen.config import settings
    sid = await session_store.create_session(
        user_id=guest_user.id, kind="guest", ip="127.0.0.1", user_agent="test"
    )
    client.cookies.set(settings.session_cookie_name, sid)
    resp = await client.get(f"/api/games/{active_game.id}")
    assert resp.status_code == 404
