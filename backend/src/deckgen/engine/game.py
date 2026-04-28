"""Game engine public API.

Four public functions — nothing else should be imported from this module:
  roll_dice(db, game_id, user_id) -> DiceRoll
  commit_turn(db, game_id, user_id) -> EndTurnResponse
  load_game_for_user(db, game_id, user_id) -> GameState
  new_game_state_for_player(game_row, player_name, player_class) -> GameState
"""

import random
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from deckgen.engine import ai_turn, chapters, narrative, persistence
from deckgen.engine.dice import outcome_type_for_dice, roll_d6
from deckgen.engine.persistence import game_state_to_response
from deckgen.models.game import Game
from deckgen.schemas.api import EndTurnResponse
from deckgen.schemas.card import GeneratedCard, GeneratedDeck, StoryOutcome
from deckgen.schemas.game import (
    DiceRoll, GamePhase, GameState, GameStatus, Player, PlayerClass, TurnEvent,
)
from deckgen.schemas.card import OutcomeType

WIN_THRESHOLD_SP = 50


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def roll_dice(db: AsyncSession, game_id: UUID, user_id: UUID) -> DiceRoll:
    """Roll d6 for the human's turn. Phase must be 'roll' and the current
    player must be the human and the requesting user must own the game."""
    state = await persistence.load_game_state(db, game_id)
    if state is None:
        raise HTTPException(404, "Game not found.")
    _verify_owner(state, user_id)
    _require_phase(state, GamePhase.ROLL)
    _require_human_current(state)

    if state.status == GameStatus.ENDED:
        raise HTTPException(409, "Game has ended.")

    roll = roll_d6()
    state.pending_dice = roll
    state.phase = GamePhase.CARD
    state.updated_at = datetime.now(timezone.utc)

    await persistence.save_game_state(db, state)
    return roll


async def commit_turn(
    db: AsyncSession, game_id: UUID, user_id: UUID,
) -> EndTurnResponse:
    """Commit the human's turn using the pending dice, draw a card, award SP,
    generate narrative. Then run the AI companions' round. Check win condition.
    Returns the human event, AI events, and updated game state."""
    state = await persistence.load_game_state(db, game_id)
    if state is None:
        raise HTTPException(404, "Game not found.")
    _verify_owner(state, user_id)
    _require_phase(state, GamePhase.CARD)
    _require_human_current(state)
    if state.pending_dice is None:
        raise HTTPException(409, "No pending dice roll.")

    # --- Human's turn ---
    state.phase = GamePhase.AI_THINKING
    human_event = await _resolve_turn_for_player(
        state=state,
        player_index=0,
        dice_roll=state.pending_dice,
    )
    state.pending_dice = None
    state.turn_events.append(human_event)
    state.narrative_log.append(human_event.narrative)
    state.turn_number += 1

    # Check for human win before AI plays
    if _check_winner(state):
        await _finalize_ended(state)
        await persistence.save_game_state(db, state)
        return _build_response(state, human_event, ai_events=[])

    # --- AI round ---
    ai_events = await ai_turn.run_ai_round(state, human_event)
    for ev in ai_events:
        state.turn_events.append(ev)
        state.narrative_log.append(ev.narrative)
        state.turn_number += 1
        if _check_winner(state):
            break

    # --- End of round: advance round counter, maybe chapter ---
    state.round_number += 1
    state.current_player_index = 0
    if state.status != GameStatus.ENDED:
        chapters.maybe_advance_chapter(state)
        state.phase = GamePhase.ROLL

    if _check_winner(state):
        await _finalize_ended(state)

    await persistence.save_game_state(db, state)
    return _build_response(state, human_event, ai_events)


async def load_game_for_user(
    db: AsyncSession, game_id: UUID, user_id: UUID,
) -> GameState:
    """Load a game for read access. Verifies ownership.
    Raises 404 if missing, 403 if not owner."""
    state = await persistence.load_game_state(db, game_id)
    if state is None:
        raise HTTPException(404, "Game not found.")
    _verify_owner(state, user_id)
    return state


def new_game_state_for_player(
    game_row: Game,
    player_name: str,
    player_class: PlayerClass,
) -> GameState:
    """Build an in-memory GameState from a ready game row. Thin helper
    used after generation completes to validate the assembled state."""
    return persistence._state_from_rows(game_row, [])


# ---------------------------------------------------------------------------
# Internal helpers — guards
# ---------------------------------------------------------------------------

def _verify_owner(state: GameState, user_id: UUID) -> None:
    if state.owner_user_id != user_id:
        raise HTTPException(403, "Not your game.")


def _require_phase(state: GameState, expected: GamePhase) -> None:
    if state.phase != expected:
        raise HTTPException(409, f"Game not in {expected.value} phase.")


def _require_human_current(state: GameState) -> None:
    if state.current_player_index != 0:
        raise HTTPException(409, "Not your turn.")
    if not state.players[0].is_human:
        raise HTTPException(500, "Corrupt state: index 0 is not the human.")


# ---------------------------------------------------------------------------
# Internal helpers — turn resolution
# ---------------------------------------------------------------------------

async def _resolve_turn_for_player(
    state: GameState,
    player_index: int,
    dice_roll: DiceRoll,
) -> TurnEvent:
    """Draw a card, pick the outcome matching the dice, award SP, generate
    narrative. Works for both human and AI players."""
    player = state.players[player_index]

    card = _draw_card(state)
    outcome_type = outcome_type_for_dice(dice_roll.result_type)
    outcome = _select_outcome(card, outcome_type)
    player.story_points += outcome.story_points
    player.last_outcome = outcome_type

    if player.is_human:
        narrative_text = await narrative.generate_for_human(
            player=player,
            card=card,
            outcome=outcome,
            chapter_title=state.chapter_title,
            recent_events=state.turn_events[-3:],
        )
    else:
        # AI turns use the card's built-in consequence as a placeholder.
        # The batched reaction call in ai_turn.run_ai_round fills ai_dialogue later.
        narrative_text = outcome.consequence

    return TurnEvent(
        turn_number=state.turn_number,
        round_number=state.round_number,
        chapter=state.chapter,
        player_id=player.id,
        player_name=player.name,
        player_class=player.player_class,
        is_human=player.is_human,
        dice_roll=dice_roll,
        card_drawn=card,
        outcome=outcome,
        narrative=narrative_text,
        story_points_gained=outcome.story_points,
    )


def _select_outcome(card: GeneratedCard, outcome_type: OutcomeType) -> StoryOutcome:
    match outcome_type:
        case OutcomeType.TRIUMPH:
            return card.triumph
        case OutcomeType.MIXED:
            return card.mixed
        case OutcomeType.PERIL:
            return card.peril


def _draw_card(state: GameState) -> GeneratedCard:
    """Pop the top card from card_deck_order; reshuffle discard if empty."""
    if not state.card_deck_order:
        _reshuffle_discard(state)
    card_id = state.card_deck_order.pop(0)
    state.discard_pile.append(card_id)
    return _card_by_id(state.deck, card_id)


def _reshuffle_discard(state: GameState) -> None:
    """Triggered when deck runs dry. Rare — games typically end first."""
    if not state.discard_pile:
        raise RuntimeError("Both deck and discard empty — impossible state.")
    shuffled = list(state.discard_pile)
    random.shuffle(shuffled)
    state.card_deck_order = shuffled
    state.discard_pile = []
    state.narrative_log.append("\u2014 the weave of fate unravels and re-forms \u2014")


def _card_by_id(deck: GeneratedDeck, card_id: UUID) -> GeneratedCard:
    for card in deck.cards:
        if card.id == card_id:
            return card
    raise RuntimeError(f"Card {card_id} not in deck.")


# ---------------------------------------------------------------------------
# Internal helpers — win condition and end-game
# ---------------------------------------------------------------------------

def _check_winner(state: GameState) -> bool:
    """True if any player has reached WIN_THRESHOLD_SP. Sets winner_id on
    the first such player (ties: lowest index wins, i.e. human wins ties)."""
    for player in state.players:
        if player.story_points >= WIN_THRESHOLD_SP:
            state.winner_id = player.id
            return True
    return False


async def _finalize_ended(state: GameState) -> None:
    """Generate victory narrative and set terminal fields."""
    winner = next(p for p in state.players if p.id == state.winner_id)
    state.status = GameStatus.ENDED
    state.phase = GamePhase.ENDED
    state.updated_at = datetime.now(timezone.utc)
    victory_text = await narrative.generate_victory(winner=winner, final_state=state)
    state.narrative_log.append(victory_text)


def _build_response(
    state: GameState,
    human_event: TurnEvent,
    ai_events: list[TurnEvent],
) -> EndTurnResponse:
    return EndTurnResponse(
        human_event=human_event,
        ai_events=ai_events,
        new_state=game_state_to_response(state),
    )
