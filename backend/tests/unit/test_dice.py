"""Unit tests for engine/dice.py (§15.3 — 100% coverage requirement)."""

import random

import pytest

from deckgen.engine.dice import outcome_type_for_dice, roll_d6
from deckgen.schemas.card import OutcomeType
from deckgen.schemas.game import DiceResultType


# ---------------------------------------------------------------------------
# All six d6 values produce correct tier mappings
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value,expected_tier,expected_label", [
    (1, DiceResultType.PERIL,   "Peril!"),
    (2, DiceResultType.PERIL,   "Setback"),
    (3, DiceResultType.MIXED,   "Uncertain"),
    (4, DiceResultType.MIXED,   "Mixed Fate"),
    (5, DiceResultType.TRIUMPH, "Success"),
    (6, DiceResultType.TRIUMPH, "Triumph!"),
])
def test_roll_d6_all_values(value, expected_tier, expected_label):
    rng = random.Random()
    rng.randint = lambda a, b: value  # type: ignore[method-assign]
    result = roll_d6(rng=rng)
    assert result.value == value
    assert result.result_type == expected_tier
    assert result.label == expected_label


def test_roll_d6_seeded_reproducible():
    """Same seed → same sequence."""
    rng_a = random.Random(42)
    rng_b = random.Random(42)
    results_a = [roll_d6(rng=rng_a) for _ in range(20)]
    results_b = [roll_d6(rng=rng_b) for _ in range(20)]
    assert [r.value for r in results_a] == [r.value for r in results_b]


def test_roll_d6_value_in_range():
    """Without seeding, value is always 1-6."""
    for _ in range(100):
        result = roll_d6()
        assert 1 <= result.value <= 6


# ---------------------------------------------------------------------------
# outcome_type_for_dice maps every DiceResultType correctly
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("dice_type,expected_outcome", [
    (DiceResultType.TRIUMPH, OutcomeType.TRIUMPH),
    (DiceResultType.MIXED,   OutcomeType.MIXED),
    (DiceResultType.PERIL,   OutcomeType.PERIL),
])
def test_outcome_type_for_dice(dice_type, expected_outcome):
    assert outcome_type_for_dice(dice_type) == expected_outcome
