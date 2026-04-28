"""Unit tests for engine/chapters.py (§11, §15.3)."""

import pytest

from deckgen.engine.chapters import CHAPTER_LENGTH_ROUNDS, maybe_advance_chapter

# Import the game-state factory from conftest (it's a plain function, not a fixture)
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from conftest import make_game_state


# ---------------------------------------------------------------------------
# maybe_advance_chapter
# ---------------------------------------------------------------------------

class TestMaybeAdvanceChapter:
    """Chapter advances every CHAPTER_LENGTH_ROUNDS rounds (default: 4)."""

    def test_no_advance_on_round_1(self):
        state = make_game_state(round_number=1, chapter=1)
        maybe_advance_chapter(state)
        assert state.chapter == 1

    def test_no_advance_on_round_3(self):
        state = make_game_state(round_number=3, chapter=1)
        maybe_advance_chapter(state)
        assert state.chapter == 1

    def test_advances_to_chapter_2_on_round_5(self):
        # round 5 = second chapter (rounds 5-8)
        state = make_game_state(round_number=5, chapter=1)
        maybe_advance_chapter(state)
        assert state.chapter == 2

    def test_advances_to_chapter_3_on_round_9(self):
        state = make_game_state(round_number=9, chapter=1)
        maybe_advance_chapter(state)
        assert state.chapter == 3

    def test_no_advance_when_already_correct_chapter(self):
        state = make_game_state(round_number=5, chapter=2)
        narrative_before = len(state.narrative_log)
        maybe_advance_chapter(state)
        assert state.chapter == 2
        assert len(state.narrative_log) == narrative_before  # no log entry added

    def test_chapter_title_updated_on_advance(self):
        state = make_game_state(round_number=5, chapter=1)
        expected_title = state.deck.chapter_titles[1]  # index 1 = chapter 2
        maybe_advance_chapter(state)
        assert state.chapter_title == expected_title

    def test_narrative_log_entry_added_on_advance(self):
        state = make_game_state(round_number=5, chapter=1)
        before = len(state.narrative_log)
        maybe_advance_chapter(state)
        assert len(state.narrative_log) == before + 1
        assert "Chapter 2" in state.narrative_log[-1]

    def test_clamps_to_last_chapter_title(self):
        """If rounds exceed available titles, chapter stays at max title index."""
        state = make_game_state(round_number=100, chapter=1)
        num_titles = len(state.deck.chapter_titles)
        maybe_advance_chapter(state)
        assert state.chapter == num_titles
        assert state.chapter_title == state.deck.chapter_titles[-1]

    def test_chapter_length_rounds_constant_is_4(self):
        assert CHAPTER_LENGTH_ROUNDS == 4

    def test_boundary_round_4_still_chapter_1(self):
        """Round 4 is still within chapter 1 (advance happens at round 5)."""
        state = make_game_state(round_number=4, chapter=1)
        maybe_advance_chapter(state)
        assert state.chapter == 1

    def test_boundary_round_8_still_chapter_2(self):
        """Round 8 is still within chapter 2; chapter 3 starts at round 9."""
        state = make_game_state(round_number=8, chapter=2)
        maybe_advance_chapter(state)
        assert state.chapter == 2
