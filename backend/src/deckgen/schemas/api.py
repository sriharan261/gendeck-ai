from typing import Optional
from uuid import UUID
from datetime import datetime
from pydantic import BaseModel, EmailStr, Field, ConfigDict

from deckgen.schemas.theme import ThemeInput
from deckgen.schemas.game import GameStatus, GamePhase, Player, TurnEvent, DiceRoll
from deckgen.schemas.card import GeneratedDeck


# ---- Auth ----

class LoginRequest(BaseModel):
    email: EmailStr


class VerifyRequest(BaseModel):
    token: str = Field(..., min_length=32, max_length=128)


class GameSummary(BaseModel):
    id: UUID
    theme_summary: str
    status: GameStatus
    current_player_index: int
    turn_number: int
    updated_at: datetime


class MeResponse(BaseModel):
    user_id: Optional[UUID]
    email: Optional[EmailStr]
    is_guest: bool
    active_games: list[GameSummary]


# ---- Games ----

class CreateGameRequest(BaseModel):
    theme: ThemeInput
    player_name: str = Field(..., min_length=1, max_length=40)
    player_class_preference: Optional[str] = None  # hint only; AI-themed classes win


class CreateGameResponse(BaseModel):
    game_id: UUID
    status: GameStatus  # "generating" on creation
    stream_url: str  # SSE endpoint for streaming deck generation


class GameStateResponse(BaseModel):
    """Snapshot of a game, safe for the API. Strips internal-only fields
    from GameState (e.g., no raw card_deck_order — clients don't need it)."""
    id: UUID
    status: GameStatus
    phase: GamePhase
    theme_summary: str
    chapter: int
    chapter_title: str
    round_number: int
    turn_number: int
    current_player_index: int
    players: list[Player]
    deck_size_remaining: int
    turn_events: list[TurnEvent]  # full history
    pending_dice: Optional[DiceRoll]
    winner_id: Optional[UUID]
    error_message: Optional[str]


class RollDiceResponse(BaseModel):
    dice_roll: DiceRoll
    phase: GamePhase  # will be "card"


class EndTurnResponse(BaseModel):
    """Response after committing a turn. Includes the human's turn event
    plus all AI companion turn events revealed in sequence on the client."""
    human_event: TurnEvent
    ai_events: list[TurnEvent]
    new_state: GameStateResponse


# ---- Errors ----

class ErrorResponse(BaseModel):
    error_code: str  # e.g., "rate_limited", "game_not_found", "llm_failure"
    message: str     # human-readable
    request_id: str  # echo X-Request-Id for support
    retry_after: Optional[int] = None  # seconds, for 429 / 503
