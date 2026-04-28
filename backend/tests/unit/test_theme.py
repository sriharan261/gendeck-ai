"""Unit tests for theme normalization and default-theme detection (§10.4, §10.5)."""

import pytest

from deckgen.generation.pipeline import _normalize, is_default_theme
from deckgen.schemas.theme import NormalizedTheme, ThemeInput


def _make_input(prompt: str = "test", motifs=None, setting=None, tone=None) -> ThemeInput:
    """Build a ThemeInput bypassing Pydantic min_length so we can test edge cases."""
    return ThemeInput.model_construct(
        prompt=prompt,
        motifs=motifs if motifs is not None else [],
        setting=setting,
        tone=tone,
    )


# ---------------------------------------------------------------------------
# _normalize
# ---------------------------------------------------------------------------

class TestNormalize:
    def test_whitespace_collapsed(self):
        result = _normalize(_make_input(prompt="  a derelict  ship  "))
        assert result.prompt == "a derelict ship"

    def test_motifs_sorted_and_deduped(self):
        result = _normalize(_make_input(motifs=["ZEBRA", "alpha", "alpha", "Beta"]))
        assert result.motifs == ["alpha", "beta", "zebra"]

    def test_empty_motifs_stripped(self):
        result = _normalize(_make_input(motifs=["  ", "", "valid"]))
        assert result.motifs == ["valid"]

    def test_setting_stripped(self):
        result = _normalize(_make_input(setting="  Dark Forest  "))
        assert result.setting == "Dark Forest"

    def test_empty_setting_becomes_none(self):
        result = _normalize(_make_input(setting=""))
        assert result.setting is None

    def test_whitespace_only_setting_strips_to_empty_string(self):
        # "   ".strip() == "" — only the falsy-check on the original catches None
        result = _normalize(_make_input(setting="   "))
        assert result.setting == ""

    def test_tone_preserved(self):
        from deckgen.schemas.theme import Tone
        result = _normalize(_make_input(tone=Tone.HORROR))
        assert result.tone == Tone.HORROR

    def test_none_tone_preserved(self):
        result = _normalize(_make_input(tone=None))
        assert result.tone is None

    def test_empty_prompt_normalizes_to_empty_string(self):
        result = _normalize(_make_input(prompt=""))
        assert result.prompt == ""

    def test_returns_normalized_theme_type(self):
        result = _normalize(_make_input())
        assert isinstance(result, NormalizedTheme)


# ---------------------------------------------------------------------------
# is_default_theme
# ---------------------------------------------------------------------------

class TestIsDefaultTheme:
    def test_empty_prompt_no_motifs_no_setting_is_default(self):
        theme = NormalizedTheme(prompt="", tone=None, motifs=[], setting=None)
        assert is_default_theme(theme) is True

    def test_non_empty_prompt_not_default(self):
        theme = NormalizedTheme(prompt="a derelict starship", tone=None, motifs=[], setting=None)
        assert is_default_theme(theme) is False

    def test_motifs_present_not_default(self):
        theme = NormalizedTheme(prompt="", tone=None, motifs=["dragons"], setting=None)
        assert is_default_theme(theme) is False

    def test_setting_present_not_default(self):
        theme = NormalizedTheme(prompt="", tone=None, motifs=[], setting="Dark Forest")
        assert is_default_theme(theme) is False

    def test_tone_alone_does_not_affect_default(self):
        from deckgen.schemas.theme import Tone
        theme = NormalizedTheme(prompt="", tone=Tone.COZY, motifs=[], setting=None)
        assert is_default_theme(theme) is True

    def test_whitespace_prompt_after_normalize_becomes_default(self):
        # After normalization, a whitespace-only prompt becomes ""
        result = _normalize(_make_input(prompt="   "))
        assert is_default_theme(result) is True
