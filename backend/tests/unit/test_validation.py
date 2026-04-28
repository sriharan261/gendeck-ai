"""Unit tests for pipeline sanity checks (§10.9)."""

import pytest

from deckgen.generation.pipeline import SanityCheckFailed, _run_sanity_checks
from deckgen.schemas.card import GeneratedDeckEnvelope
from deckgen.schemas.companion import GeneratedCompanion, GeneratedCompanionSet
from deckgen.schemas.game import PlayerClass


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_envelope(chapter_titles=None) -> GeneratedDeckEnvelope:
    """Minimal valid deck envelope for testing sanity checks."""
    import json
    from pathlib import Path

    fixture_path = Path(__file__).parent.parent.parent / "fixtures" / "default_deck.json"
    raw = json.loads(fixture_path.read_text())
    deck = GeneratedDeckEnvelope(
        chapter_titles=chapter_titles or ["Chapter One", "Chapter Two", "Chapter Three"],
        cards=raw["cards"],
        theme_summary=raw["theme_summary"],
    )
    return deck


def _make_companions(names: list[str] | None = None) -> GeneratedCompanionSet:
    names = names or ["Grimshaw", "Sera", "Theron"]
    companions = [
        GeneratedCompanion(
            name=name,
            epithet="the Bold",
            player_class=PlayerClass.WARRIOR,
            avatar="⚔️",
            personality="A stalwart warrior who never backs down from a fight.",
        )
        for name in names
    ]
    return GeneratedCompanionSet(
        companions=companions,
        suggested_human_class=PlayerClass.ROGUE,
    )


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

def test_sanity_checks_pass_with_valid_data():
    deck = _make_envelope()
    companions = _make_companions()
    # Should not raise
    _run_sanity_checks(deck, companions, player_name="Hero")


# ---------------------------------------------------------------------------
# Chapter title validation
# ---------------------------------------------------------------------------

def test_sanity_check_rejects_duplicate_chapter_titles():
    deck = _make_envelope(chapter_titles=["Same Title", "Same Title", "Third"])
    companions = _make_companions()
    with pytest.raises(SanityCheckFailed) as exc:
        _run_sanity_checks(deck, companions, player_name="Hero")
    assert exc.value.code == "duplicate_chapter_titles"


def test_sanity_check_case_insensitive_chapter_title_check():
    deck = _make_envelope(chapter_titles=["THE GATHERING", "The Gathering", "Third"])
    companions = _make_companions()
    with pytest.raises(SanityCheckFailed) as exc:
        _run_sanity_checks(deck, companions, player_name="Hero")
    assert exc.value.code == "duplicate_chapter_titles"


# ---------------------------------------------------------------------------
# Companion name validation
# ---------------------------------------------------------------------------

def test_sanity_check_rejects_duplicate_companion_names():
    companions = _make_companions(names=["Grimshaw", "Grimshaw", "Theron"])
    deck = _make_envelope()
    with pytest.raises(SanityCheckFailed) as exc:
        _run_sanity_checks(deck, companions, player_name="Hero")
    assert exc.value.code == "duplicate_companion_names"


def test_sanity_check_rejects_player_companion_name_collision():
    companions = _make_companions(names=["Hero", "Sera", "Theron"])
    deck = _make_envelope()
    with pytest.raises(SanityCheckFailed) as exc:
        _run_sanity_checks(deck, companions, player_name="Hero")
    assert exc.value.code == "companion_name_collision"


def test_sanity_check_name_collision_is_case_insensitive():
    companions = _make_companions(names=["HERO", "Sera", "Theron"])
    deck = _make_envelope()
    with pytest.raises(SanityCheckFailed) as exc:
        _run_sanity_checks(deck, companions, player_name="hero")
    assert exc.value.code == "companion_name_collision"


# ---------------------------------------------------------------------------
# SanityCheckFailed has correct attributes
# ---------------------------------------------------------------------------

def test_sanity_check_failed_has_code_and_message():
    exc = SanityCheckFailed("test_code", "Human-readable message.")
    assert exc.code == "test_code"
    assert exc.user_message == "Human-readable message."
    assert str(exc) == "Human-readable message."
