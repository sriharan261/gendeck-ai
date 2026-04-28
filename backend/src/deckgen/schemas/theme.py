from typing import Optional
from enum import StrEnum
from pydantic import BaseModel, Field, ConfigDict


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
