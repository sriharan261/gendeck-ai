"""Chapter progression logic.

Chapter advances on a fixed cadence every CHAPTER_LENGTH_ROUNDS rounds.
The chapter counter is derived from round_number — no separate accumulator.
"""

from deckgen.schemas.game import GameState

CHAPTER_LENGTH_ROUNDS = 4


def maybe_advance_chapter(state: GameState) -> None:
    """Call at end of each round, after round_number has been incremented.
    Advances chapter if the new round_number crosses a chapter boundary.
    Clamps to the last available title when rounds exceed the title list."""
    chapter_titles = state.deck.chapter_titles
    expected_chapter = min(
        1 + (state.round_number - 1) // CHAPTER_LENGTH_ROUNDS,
        len(chapter_titles),
    )

    if expected_chapter != state.chapter:
        state.chapter = expected_chapter
        state.chapter_title = chapter_titles[expected_chapter - 1]
        state.narrative_log.append(
            f"\u2501\u2501 Chapter {expected_chapter}: {state.chapter_title} \u2501\u2501"
        )
