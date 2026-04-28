"""SQLAlchemy ↔ Pydantic seam for game state.

load_game_state  — row + turn rows → GameState
save_game_state  — mutated GameState → UPDATE games + INSERT new turns
game_state_to_response — GameState → GameStateResponse (API-safe projection)
"""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import update, select, func
from sqlalchemy.ext.asyncio import AsyncSession

from deckgen.models.game import Game
from deckgen.models.turn import Turn
from deckgen.schemas.api import GameStateResponse
from deckgen.schemas.card import GeneratedDeck
from deckgen.schemas.game import (
    GameState, GameStatus, GamePhase, Player, TurnEvent, DiceRoll,
)


async def load_game_state(db: AsyncSession, game_id: UUID) -> GameState:
    """Load game + turn rows from DB and assemble in-memory GameState.
    Returns None if the game row is missing (caller raises 404)."""
    game = await db.get(Game, game_id)
    if game is None:
        return None  # type: ignore[return-value]  # caller must check

    turns = (
        await db.execute(
            select(Turn)
            .where(Turn.game_id == game_id)
            .order_by(Turn.turn_number)
        )
    ).scalars().all()

    return _state_from_rows(game, list(turns))


def _state_from_rows(game: Game, turns: list[Turn]) -> GameState:
    all_players = [Player.model_validate(p) for p in game.players_json]
    return GameState(
        id=game.id,
        owner_user_id=game.owner_user_id,
        status=GameStatus(game.status),
        phase=GamePhase(game.phase),
        theme_prompt=game.theme_prompt,
        theme_summary=game.theme_summary,
        deck=GeneratedDeck.model_validate(game.deck_json),
        companions=[p for p in all_players if not p.is_human],
        players=all_players,
        current_player_index=game.current_player_index,
        turn_number=game.turn_number,
        round_number=game.round_number,
        chapter=game.chapter,
        chapter_title=game.chapter_title,
        card_deck_order=[UUID(s) for s in game.card_deck_order_json],
        discard_pile=[UUID(s) for s in game.discard_pile_json],
        turn_events=[TurnEvent.model_validate(t.event_json) for t in turns],
        narrative_log=[e.narrative for e in [TurnEvent.model_validate(t.event_json) for t in turns]],
        pending_dice=(
            DiceRoll.model_validate(game.pending_dice_json)
            if game.pending_dice_json else None
        ),
        winner_id=game.winner_id,
        error_message=game.error_message,
        created_at=game.created_at,
        updated_at=game.updated_at,
    )


async def save_game_state(db: AsyncSession, state: GameState) -> None:
    """Persist a mutated GameState. Updates the games row in-place, inserts
    any new turn events (those beyond what's already in the turns table).
    Uses the session's implicit transaction; caller controls commit."""
    await db.execute(
        update(Game)
        .where(Game.id == state.id)
        .values(
            status=state.status.value,
            phase=state.phase.value,
            current_player_index=state.current_player_index,
            turn_number=state.turn_number,
            round_number=state.round_number,
            chapter=state.chapter,
            chapter_title=state.chapter_title,
            players_json=[p.model_dump(mode="json") for p in state.players],
            card_deck_order_json=[str(u) for u in state.card_deck_order],
            discard_pile_json=[str(u) for u in state.discard_pile],
            pending_dice_json=(
                state.pending_dice.model_dump(mode="json")
                if state.pending_dice else None
            ),
            winner_id=state.winner_id,
            error_message=state.error_message,
            updated_at=datetime.now(timezone.utc),
        )
    )

    # Append only the new turn events (those beyond the count already persisted)
    existing_count = await db.scalar(
        select(func.count()).select_from(Turn).where(Turn.game_id == state.id)
    )
    for event in state.turn_events[existing_count:]:
        db.add(Turn(
            id=event.id,
            game_id=state.id,
            turn_number=event.turn_number,
            event_json=event.model_dump(mode="json"),
            occurred_at=event.occurred_at,
        ))

    await db.commit()


def game_state_to_response(state: GameState) -> GameStateResponse:
    """Project a GameState to the API-safe GameStateResponse shape."""
    return GameStateResponse(
        id=state.id,
        status=state.status,
        phase=state.phase,
        theme_summary=state.theme_summary,
        chapter=state.chapter,
        chapter_title=state.chapter_title,
        round_number=state.round_number,
        turn_number=state.turn_number,
        current_player_index=state.current_player_index,
        players=state.players,
        deck_size_remaining=len(state.card_deck_order),
        turn_events=state.turn_events,
        pending_dice=state.pending_dice,
        winner_id=state.winner_id,
        error_message=state.error_message,
    )
