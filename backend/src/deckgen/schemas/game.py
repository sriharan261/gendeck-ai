from typing import Optional
from uuid import UUID
from datetime import datetime, timezone
from enum import StrEnum
from pydantic import BaseModel, Field, ConfigDict

from deckgen.schemas.ids import uuid_v7
from deckgen.schemas.card import GeneratedCard, GeneratedDeck, StoryOutcome, OutcomeType


class PlayerClass(StrEnum):
    # Default fantasy set, used by the default theme
    WARRIOR = "warrior"
    MAGE = "mage"
    ROGUE = "rogue"
    HEALER = "healer"
    # Themed decks can also use these generic archetypes
    SCHOLAR = "scholar"
    WANDERER = "wanderer"
    SOLDIER = "soldier"
    MYSTIC = "mystic"
    OUTCAST = "outcast"
    ARTISAN = "artisan"


class GamePhase(StrEnum):
    ROLL = "roll"              # current player needs to roll
    CARD = "card"              # dice rolled, awaiting commit
    AI_THINKING = "ai_thinking"  # AI turn in progress
    ENDED = "ended"


class GameStatus(StrEnum):
    GENERATING = "generating"  # deck generation in progress
    READY = "ready"            # deck done, game not yet started
    ACTIVE = "active"          # game in progress
    ENDED = "ended"
    FAILED = "failed"          # generation failed, see error_message


class DiceResultType(StrEnum):
    TRIUMPH = "triumph"
    MIXED = "mixed"
    PERIL = "peril"


class DiceRoll(BaseModel):
    value: int = Field(..., ge=1, le=6)
    result_type: DiceResultType
    label: str  # "Triumph!" | "Success" | "Mixed Fate" | "Uncertain" | "Setback" | "Peril!"


class Player(BaseModel):
    id: UUID = Field(default_factory=uuid_v7)
    name: str
    player_class: PlayerClass
    story_points: int = 0
    is_human: bool
    personality: Optional[str] = None
    avatar: str
    last_outcome: OutcomeType | None = None


class TurnEvent(BaseModel):
    id: UUID = Field(default_factory=uuid_v7)
    turn_number: int
    round_number: int
    chapter: int
    player_id: UUID
    player_name: str
    player_class: PlayerClass
    is_human: bool
    dice_roll: DiceRoll
    card_drawn: GeneratedCard
    outcome: StoryOutcome
    narrative: str
    ai_dialogue: Optional[str] = None
    story_points_gained: int
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class GameState(BaseModel):
    """Internal game state. Held in memory during a request, persisted
    as JSONB+rows in Postgres, never directly returned over the API.
    API consumers receive `GameStateResponse` (see schemas/api.py).
    """
    model_config = ConfigDict(arbitrary_types_allowed=False)

    id: UUID
    owner_user_id: UUID
    status: GameStatus
    phase: GamePhase

    # Theme and generation artifacts
    theme_prompt: str
    theme_summary: str
    deck: GeneratedDeck
    companions: list[Player]  # exactly 3, all is_human=False

    # Live state
    players: list[Player]  # len==4, index 0 is human, 1-3 are companions
    current_player_index: int = 0
    turn_number: int = 0
    round_number: int = 1
    chapter: int = 1
    chapter_title: str

    # Deck runtime state
    card_deck_order: list[UUID]  # UUIDs from deck.cards, in draw order
    discard_pile: list[UUID] = Field(default_factory=list)

    # History
    turn_events: list[TurnEvent] = Field(default_factory=list)
    narrative_log: list[str] = Field(default_factory=list)

    # Pending turn (set after roll, consumed by end-turn)
    pending_dice: Optional[DiceRoll] = None

    # Terminal state
    winner_id: Optional[UUID] = None
    error_message: Optional[str] = None

    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
