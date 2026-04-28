from uuid import UUID
from pydantic import BaseModel, Field, ConfigDict

from deckgen.schemas.ids import uuid_v7
from deckgen.schemas.game import PlayerClass  # noqa: F401 — referenced in forward ref below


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
    suggested_human_class: PlayerClass = Field(
        ...,
        description="AI's suggested PlayerClass for the human, chosen to complement the companions.",
    )

    @property
    def first(self) -> GeneratedCompanion:
        return self.companions[0]

    @property
    def second(self) -> GeneratedCompanion:
        return self.companions[1]

    @property
    def third(self) -> GeneratedCompanion:
        return self.companions[2]
