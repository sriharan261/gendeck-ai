from typing import Literal
from uuid import UUID
from enum import StrEnum
from pydantic import BaseModel, Field, field_validator, model_validator, ConfigDict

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


class GeneratedDeckEnvelope(BaseModel):
    """Streaming-friendly container used during LLM generation.

    Instructor's create_partial yields progressively-filled instances of this
    model. The pipeline watches `cards` growing and emits SSE events per card.
    Deck-level validators from GeneratedDeck are mirrored here so full
    validation runs at the end of the stream before persistence.
    """
    chapter_titles: list[str] = Field(default_factory=list, max_length=10)
    cards: list[GeneratedCard] = Field(default_factory=list, max_length=40)
    theme_summary: str = Field(default="", max_length=200)

    @field_validator("cards")
    @classmethod
    def unique_card_names(cls, v: list[GeneratedCard]) -> list[GeneratedCard]:
        names = [c.name.lower() for c in v]
        if len(names) != len(set(names)):
            raise ValueError("card names must be unique within a deck")
        return v

    @model_validator(mode="after")
    def has_all_card_types(self) -> "GeneratedDeckEnvelope":
        if not self.cards:
            return self
        present = {c.card_type for c in self.cards}
        missing = set(CardType) - present
        if missing:
            raise ValueError(f"deck missing card types: {sorted(missing)}")
        return self

    @model_validator(mode="after")
    def rarity_distribution_sane(self) -> "GeneratedDeckEnvelope":
        if not self.cards:
            return self
        total = len(self.cards)
        legendary = sum(1 for c in self.cards if c.rarity == CardRarity.LEGENDARY)
        if legendary / total > 0.25:
            raise ValueError(
                f"legendary cards ({legendary}/{total}) exceed 25% of deck"
            )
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
