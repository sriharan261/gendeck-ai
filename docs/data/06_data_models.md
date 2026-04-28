# 06. Data Models (Pydantic)

> [!note] **Section 6 of 17** · [↑ Index](00_README.md) · [← 05. Project Layout](05_project_layout.md) · [07. Database Schema →](07_database_schema.md)

---

## 6.1 Philosophy

Pydantic is the typed vocabulary of this system. Every system boundary — HTTP request/response, LLM input/output, internal function signatures crossing module lines — validates against a Pydantic schema. This is non-negotiable: untyped `dict` payloads never cross module boundaries in the backend.

The codebase has two parallel type systems that must not be conflated:

- **Pydantic schemas** (`backend/src/deckgen/schemas/`) — validation shapes. Used for HTTP, LLM, and internal contracts. Framework-agnostic. No SQLAlchemy, no LiteLLM.
- **SQLAlchemy ORM models** (`backend/src/deckgen/models/`) — row definitions for Postgres. Mapped to tables. Never cross into HTTP or LLM boundaries directly.

Conversion between the two happens only at well-defined seams (covered in §6.11). Nowhere else.

Pydantic v2 conventions used throughout: `BaseModel` + `model_config = ConfigDict(...)`, `Field(...)` for validation and metadata, `@field_validator` and `@model_validator` for custom rules, `StrEnum` for all enumerations.

## 6.2 Schema catalog

Every Pydantic schema in v1, what it represents, where it lives, where it's used.

| Schema | File | Represents | Used in |
|---|---|---|---|
| `ThemeInput` | `schemas/theme.py` | User's raw prompt + optional structured fields | API request, generation pipeline |
| `NormalizedTheme` | `schemas/theme.py` | Canonicalized theme after normalization | Generation pipeline, cache key input |
| `StoryOutcome` | `schemas/card.py` | One of three outcomes on a card (triumph/mixed/peril) | Card content |
| `GeneratedCard` | `schemas/card.py` | One narrative card with scene + three outcomes | LLM output, deck content |
| `GeneratedDeck` | `schemas/card.py` | Full deck — cards + metadata | LLM output, cache value, game state |
| `GeneratedCompanion` | `schemas/companion.py` | One themed AI companion | LLM output, game state |
| `GeneratedCompanionSet` | `schemas/companion.py` | Set of three companions for a game | LLM output, game state |
| `PlayerClass` | `schemas/game.py` | Enum: warrior/mage/rogue/healer (+ custom themed classes) | Player, companion |
| `Player` | `schemas/game.py` | One player in a game (human or AI) | Game state |
| `DiceRoll` | `schemas/game.py` | One d6 roll with tier mapping | Turn execution |
| `TurnEvent` | `schemas/game.py` | Record of one completed turn | Game state, turn history |
| `GameState` | `schemas/game.py` | Complete live game (internal) | Engine, persistence |
| `GamePhase` | `schemas/game.py` | Enum: roll/card/ai_thinking/ended | Game state |
| `GameStatus` | `schemas/game.py` | Enum: generating/ready/active/ended/failed | Game state |
| `CreateGameRequest` | `schemas/api.py` | POST /api/games body | API |
| `CreateGameResponse` | `schemas/api.py` | POST /api/games response (202 accepted) | API |
| `GameStateResponse` | `schemas/api.py` | GET /api/games/{id} response | API |
| `RollDiceResponse` | `schemas/api.py` | POST /api/games/{id}/roll-dice response | API |
| `EndTurnResponse` | `schemas/api.py` | POST /api/games/{id}/end-turn response | API |
| `LoginRequest` | `schemas/api.py` | POST /api/auth/login body | API |
| `VerifyRequest` | `schemas/api.py` | POST /api/auth/verify body | API |
| `MeResponse` | `schemas/api.py` | GET /api/me response | API |
| `ErrorResponse` | `schemas/api.py` | Uniform error body | API (any error) |

## 6.3 `schemas/theme.py` — theme input and normalization

```python
# schemas/theme.py
from pydantic import BaseModel, Field, ConfigDict
from typing import Optional
from enum import StrEnum


class Tone(StrEnum):
    EPIC = "epic"
    GRITTY = "gritty"
    WHIMSICAL = "whimsical"
    HORROR = "horror"
    NOIR = "noir"
    COZY = "cozy"
    SURREAL = "surreal"


class ThemeInput(BaseModel):
    """Raw user input from the prompt screen.

    Freeform prompt is required. Structured fields are optional hints
    the user can provide to steer generation.
    """
    model_config = ConfigDict(str_strip_whitespace=True)

    prompt: str = Field(..., min_length=4, max_length=500)
    tone: Optional[Tone] = None
    motifs: list[str] = Field(default_factory=list, max_length=5)
    setting: Optional[str] = Field(default=None, max_length=120)


class NormalizedTheme(BaseModel):
    """Canonicalized theme after normalization.

    The normalizer lowercases, collapses whitespace, and orders motifs
    deterministically so identical prompts produce identical cache keys.
    """
    prompt: str
    tone: Optional[Tone]
    motifs: list[str]  # sorted, lowercased, deduplicated
    setting: Optional[str]

    def cache_key_material(self) -> str:
        """Deterministic string used to compute the prompt-hash cache key."""
        parts = [
            self.prompt.lower().strip(),
            self.tone.value if self.tone else "",
            ",".join(self.motifs),
            self.setting.lower().strip() if self.setting else "",
        ]
        return "|".join(parts)
```

## 6.4 `schemas/card.py` — the core IP

The most validation-heavy file in the codebase. These are the invariants that protect the game mechanics from LLM output that wouldn't produce a playable game.

```python
# schemas/card.py
from pydantic import BaseModel, Field, field_validator, model_validator, ConfigDict
from typing import Literal
from uuid import UUID
from enum import StrEnum
from deckgen.schemas.ids import uuid_v7


class CardType(StrEnum):
    DISCOVERY = "discovery"
    ENCOUNTER = "encounter"
    MYSTERY = "mystery"
    PROPHECY = "prophecy"
    TRIAL = "trial"


class CardRarity(StrEnum):
    COMMON = "common"
    RARE = "rare"
    LEGENDARY = "legendary"


class OutcomeType(StrEnum):
    TRIUMPH = "triumph"
    MIXED = "mixed"
    PERIL = "peril"


# SP ranges per tier — INVARIANT of the game mechanic, enforced on generation
SP_RANGE = {
    OutcomeType.TRIUMPH: (6, 10),
    OutcomeType.MIXED: (2, 5),
    OutcomeType.PERIL: (0, 1),
}


class StoryOutcome(BaseModel):
    outcome_type: OutcomeType
    narrative_text: str = Field(..., min_length=40, max_length=600)
    story_points: int = Field(..., ge=0, le=10)
    consequence: str = Field(..., min_length=10, max_length=200)

    @model_validator(mode="after")
    def sp_matches_tier(self) -> "StoryOutcome":
        lo, hi = SP_RANGE[self.outcome_type]
        if not (lo <= self.story_points <= hi):
            raise ValueError(
                f"story_points={self.story_points} out of range {lo}-{hi} "
                f"for outcome_type={self.outcome_type}"
            )
        return self


class GeneratedCard(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    id: UUID = Field(default_factory=uuid_v7)
    name: str = Field(..., min_length=3, max_length=80)
    card_type: CardType
    rarity: CardRarity
    icon: str = Field(..., min_length=1, max_length=8)  # emoji
    scene_description: str = Field(..., min_length=50, max_length=400)
    triumph: StoryOutcome
    mixed: StoryOutcome
    peril: StoryOutcome

    @model_validator(mode="after")
    def outcomes_match_their_tiers(self) -> "GeneratedCard":
        if self.triumph.outcome_type != OutcomeType.TRIUMPH:
            raise ValueError("triumph slot must contain a TRIUMPH outcome")
        if self.mixed.outcome_type != OutcomeType.MIXED:
            raise ValueError("mixed slot must contain a MIXED outcome")
        if self.peril.outcome_type != OutcomeType.PERIL:
            raise ValueError("peril slot must contain a PERIL outcome")
        return self


class GeneratedDeck(BaseModel):
    id: UUID = Field(default_factory=uuid_v7)
    theme_summary: str = Field(..., min_length=10, max_length=200)
    chapter_titles: list[str] = Field(..., min_length=3, max_length=10)
    cards: list[GeneratedCard] = Field(..., min_length=18, max_length=40)

    @field_validator("cards")
    @classmethod
    def unique_card_names(cls, v: list[GeneratedCard]) -> list[GeneratedCard]:
        names = [c.name.lower() for c in v]
        if len(names) != len(set(names)):
            raise ValueError("card names must be unique within a deck")
        return v

    @model_validator(mode="after")
    def has_all_card_types(self) -> "GeneratedDeck":
        """Every card type must have at least one card. AI still chooses
        the distribution, but we ensure no type is missing entirely —
        otherwise the game loses thematic breadth."""
        present = {c.card_type for c in self.cards}
        missing = set(CardType) - present
        if missing:
            raise ValueError(f"deck missing card types: {sorted(missing)}")
        return self

    @model_validator(mode="after")
    def rarity_distribution_sane(self) -> "GeneratedDeck":
        """Legendary cards should be rare. If the LLM produced a deck
        where >25% are legendary, reject — the game becomes unbalanced."""
        total = len(self.cards)
        legendary = sum(1 for c in self.cards if c.rarity == CardRarity.LEGENDARY)
        if legendary / total > 0.25:
            raise ValueError(
                f"legendary cards ({legendary}/{total}) exceed 25% of deck"
            )
        return self
```

## 6.5 `schemas/companion.py` — themed companions

```python
# schemas/companion.py
from pydantic import BaseModel, Field, ConfigDict
from uuid import UUID
from deckgen.schemas.ids import uuid_v7
from deckgen.schemas.game import PlayerClass


class GeneratedCompanion(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    id: UUID = Field(default_factory=uuid_v7)
    name: str = Field(..., min_length=2, max_length=40)
    epithet: str = Field(..., min_length=3, max_length=60)
    player_class: PlayerClass
    avatar: str = Field(..., min_length=1, max_length=8)  # emoji
    personality: str = Field(..., min_length=20, max_length=250)


class GeneratedCompanionSet(BaseModel):
    """Exactly three companions — matches the base game's 1H+3AI shape."""
    companions: list[GeneratedCompanion] = Field(..., min_length=3, max_length=3)

    @property
    def first(self) -> GeneratedCompanion: return self.companions[0]
    @property
    def second(self) -> GeneratedCompanion: return self.companions[1]
    @property
    def third(self) -> GeneratedCompanion: return self.companions[2]
```

## 6.6 `schemas/game.py` — engine's vocabulary

```python
# schemas/game.py
from pydantic import BaseModel, Field, ConfigDict
from typing import Optional
from uuid import UUID
from datetime import datetime, timezone
from enum import StrEnum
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
```

## 6.7 `schemas/api.py` — HTTP boundary

One Pydantic class per inbound request, one per outbound response. No reuse of internal schemas at the API boundary — even when the shape happens to be identical, we declare a separate API type. This prevents accidental internal-field leakage and lets the API evolve independently.

```python
# schemas/api.py
from pydantic import BaseModel, EmailStr, Field, ConfigDict
from typing import Optional
from uuid import UUID
from datetime import datetime
from deckgen.schemas.theme import ThemeInput
from deckgen.schemas.game import (
    GameStatus, GamePhase, Player, TurnEvent, DiceRoll
)
from deckgen.schemas.card import GeneratedDeck


# ---- Auth ----

class LoginRequest(BaseModel):
    email: EmailStr


class VerifyRequest(BaseModel):
    token: str = Field(..., min_length=32, max_length=128)


class MeResponse(BaseModel):
    user_id: Optional[UUID]
    email: Optional[EmailStr]
    is_guest: bool
    active_games: list["GameSummary"]  # forward ref


class GameSummary(BaseModel):
    id: UUID
    theme_summary: str
    status: GameStatus
    current_player_index: int
    turn_number: int
    updated_at: datetime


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
```

## 6.8 Generation validators — the guardrails

The validators in §6.4 are the guardrails that protect game mechanics from LLM output. Summarized for quick reference:

| Validator | On | Enforces |
|---|---|---|
| `StoryOutcome.sp_matches_tier` | each outcome | `story_points` within tier range (triumph 6–10, mixed 2–5, peril 0–1) |
| `GeneratedCard.outcomes_match_their_tiers` | each card | Three outcome slots contain matching `outcome_type` values |
| `StoryOutcome.narrative_text` length | each outcome | 40–600 chars (prevents empty or runaway prose) |
| `StoryOutcome.consequence` length | each outcome | 10–200 chars (AI-turn narration needs a short summary) |
| `GeneratedDeck.unique_card_names` | deck | No two cards share a name within one deck |
| `GeneratedDeck.has_all_card_types` | deck | All 5 card types present (AI still chooses the mix) |
| `GeneratedDeck.rarity_distribution_sane` | deck | ≤25% of cards are legendary |
| `GeneratedDeck.cards` length | deck | 18 ≤ N ≤ 40 |
| `GeneratedDeck.chapter_titles` length | deck | 3–10 themed chapter titles supplied |

**What happens when validation fails.** `llm_client.py` catches `pydantic.ValidationError`, feeds the error message back to the model as a corrective prompt, and retries (up to 2 retries, 3 total attempts). If all attempts fail, the error propagates to the pipeline, the game is marked `status=FAILED`, and the user sees a "try a different prompt" screen (§4.11).

**What is deliberately NOT validated.** Content quality, tone consistency, theme adherence, narrative coherence. These are LLM responsibilities. We validate structure and game-mechanic invariants only. Over-validating content creates retry loops over aesthetic judgments that can't be automated.

## 6.9 ID generation

```python
# schemas/ids.py
import uuid
import uuid_utils  # dep: uuid-utils (C-backed, fast)

def uuid_v7() -> uuid.UUID:
    """Time-ordered UUID v7. Used as default_factory on every entity.

    Better index locality in Postgres than v4 because rows inserted
    close in time sort close in the index — substantial perf win for
    the common "latest N games" / "recent turns" queries.
    """
    return uuid.UUID(bytes=uuid_utils.uuid7().bytes)
```

**Postgres mapping:** SQLAlchemy column type is `UUID(as_uuid=True)`, Postgres column type is `UUID`. Pydantic serializes to string form automatically.

**Why v7 over v4.** Same format, same libraries, same size — but rows inserted in the same second share a common prefix, so B-tree indexes stay hot and sequential scans over "recent" subsets are fast. No downside for this product.

## 6.10 Enum catalog

Every StrEnum in v1, in one place for reference:

```python
# From schemas/theme.py
Tone: EPIC | GRITTY | WHIMSICAL | HORROR | NOIR | COZY | SURREAL

# From schemas/card.py
CardType: DISCOVERY | ENCOUNTER | MYSTERY | PROPHECY | TRIAL
CardRarity: COMMON | RARE | LEGENDARY
OutcomeType: TRIUMPH | MIXED | PERIL

# From schemas/game.py
PlayerClass: WARRIOR | MAGE | ROGUE | HEALER | SCHOLAR | WANDERER
             | SOLDIER | MYSTIC | OUTCAST | ARTISAN
GamePhase: ROLL | CARD | AI_THINKING | ENDED
GameStatus: GENERATING | READY | ACTIVE | ENDED | FAILED
DiceResultType: TRIUMPH | MIXED | PERIL

# From auth (schemas/auth.py — introduced in §8)
SessionKind: GUEST | AUTHENTICATED
```

**Convention:** string values are lowercased, separator is underscore (e.g., `"ai_thinking"`). JSON round-trips as strings. Adding a new enum value requires a migration only if the enum is stored as a Postgres `ENUM` type; we use `VARCHAR` columns with a check constraint instead, so additions are migration-free.

## 6.11 Pydantic ↔ SQLAlchemy conversion seam

The boundary between the two type systems is explicit and lives in two places only: `engine/game.py` (loads/saves `GameState`) and `auth/session.py` (loads/saves users and sessions). Elsewhere, code works in one system or the other — never both.

**Canonical pattern — loading a game:**

```python
# engine/game.py
async def load_game(session: AsyncSession, game_id: UUID) -> GameState:
    """Hydrate a GameState from the `games` row + `turns` rows."""
    game_row: GameRow = await session.get_one(GameRow, game_id)
    turn_rows = await session.execute(
        select(TurnRow).where(TurnRow.game_id == game_id).order_by(TurnRow.turn_number)
    )
    return _game_state_from_rows(game_row, turn_rows.scalars().all())


def _game_state_from_rows(game_row: GameRow, turn_rows: list[TurnRow]) -> GameState:
    """Pure function. Takes ORM rows, returns a validated Pydantic GameState."""
    # game_row.deck_json is the GeneratedDeck as JSONB
    deck = GeneratedDeck.model_validate(game_row.deck_json)
    # game_row.players_json is list[Player] as JSONB
    players = [Player.model_validate(p) for p in game_row.players_json]
    turn_events = [TurnEvent.model_validate(t.event_json) for t in turn_rows]
    return GameState(
        id=game_row.id,
        owner_user_id=game_row.owner_user_id,
        status=GameStatus(game_row.status),
        phase=GamePhase(game_row.phase),
        # ...remaining top-level fields from game_row columns
        deck=deck,
        players=players,
        turn_events=turn_events,
        # ...
    )
```

**Canonical pattern — saving a game:**

```python
async def save_game(session: AsyncSession, state: GameState) -> None:
    """Persist a GameState back to rows. Called in a transaction per turn."""
    await session.execute(
        update(GameRow)
        .where(GameRow.id == state.id)
        .values(
            status=state.status.value,
            phase=state.phase.value,
            current_player_index=state.current_player_index,
            turn_number=state.turn_number,
            round_number=state.round_number,
            chapter=state.chapter,
            chapter_title=state.chapter_title,
            players_json=[p.model_dump(mode="json") for p in state.players],
            pending_dice_json=(
                state.pending_dice.model_dump(mode="json") if state.pending_dice else None
            ),
            winner_id=state.winner_id,
            updated_at=datetime.now(timezone.utc),
        )
    )
    # Insert any new turn events (only the tail — earlier events are already stored)
    existing_count = await session.scalar(
        select(func.count()).select_from(TurnRow).where(TurnRow.game_id == state.id)
    )
    for event in state.turn_events[existing_count:]:
        session.add(TurnRow(
            id=event.id,
            game_id=state.id,
            turn_number=event.turn_number,
            event_json=event.model_dump(mode="json"),
            occurred_at=event.occurred_at,
        ))
```

**Canonical pattern — API response from internal state:**

```python
# routes/games.py
def game_state_to_response(state: GameState) -> GameStateResponse:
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
```

Three small, explicit translation functions. No framework magic, no `orm_mode`, no implicit conversions. When a field changes shape, exactly one function needs updating.

## 6.12 Example JSON payloads

**`ThemeInput`** — user submits the prompt screen:
```json
{
  "prompt": "A derelict starship orbiting a dying sun",
  "tone": "horror",
  "motifs": ["isolation", "entropy", "forgotten names"],
  "setting": "deep space, 31st century"
}
```

**`GeneratedCard`** — one card from a sci-fi deck:
```json
{
  "id": "018f3a2b-7c4d-7890-b123-4567890abcde",
  "name": "The Cold Airlock",
  "card_type": "trial",
  "rarity": "rare",
  "icon": "🚪",
  "scene_description": "The outer airlock's telltale blinks amber. Its cycle began six hours ago and has not completed. Something is holding the door open from the other side.",
  "triumph": {
    "outcome_type": "triumph",
    "narrative_text": "You override the lock from the maintenance port...",
    "story_points": 8,
    "consequence": "Airlock secured — the cold held at bay for another watch."
  },
  "mixed": {
    "outcome_type": "mixed",
    "narrative_text": "The door closes, but not before frost rimes the bulkhead and your suit sings a warning...",
    "story_points": 4,
    "consequence": "Airlock closed — but the cold took something with it."
  },
  "peril": {
    "outcome_type": "peril",
    "narrative_text": "The door will not close. It will never close again...",
    "story_points": 0,
    "consequence": "Airlock lost — the ship speaks only in alarm now."
  }
}
```

**`CreateGameResponse`** — returned on POST /api/games:
```json
{
  "game_id": "018f3a2b-7c4d-7890-b123-4567890abcde",
  "status": "generating",
  "stream_url": "/api/games/018f3a2b-7c4d-7890-b123-4567890abcde/deck-stream"
}
```

**`ErrorResponse`** — uniform shape for any error:
```json
{
  "error_code": "rate_limited",
  "message": "You've reached your daily limit of 10 deck generations. Try again in 6 hours.",
  "request_id": "req_01hzy9v2abcd",
  "retry_after": 21600
}
```


