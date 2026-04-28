"""d6 rolling and outcome-tier mapping.

Dice rolling uses the module-level random by default. Tests inject a seeded
Random for reproducibility (pass rng= keyword argument).
"""

import random

from deckgen.schemas.card import OutcomeType
from deckgen.schemas.game import DiceRoll, DiceResultType

# d6 → outcome tier. Base-game ratio: 5–6 triumph, 3–4 mixed, 1–2 peril.
_TIER_BY_VALUE: dict[int, DiceResultType] = {
    1: DiceResultType.PERIL,
    2: DiceResultType.PERIL,
    3: DiceResultType.MIXED,
    4: DiceResultType.MIXED,
    5: DiceResultType.TRIUMPH,
    6: DiceResultType.TRIUMPH,
}

_LABEL_BY_VALUE: dict[int, str] = {
    1: "Peril!",
    2: "Setback",
    3: "Uncertain",
    4: "Mixed Fate",
    5: "Success",
    6: "Triumph!",
}


def roll_d6(*, rng: random.Random | None = None) -> DiceRoll:
    """Roll d6 and map to outcome tier + label.
    Accepts an optional Random instance for testing (seeded rolls)."""
    r = rng or random
    value = r.randint(1, 6)
    return DiceRoll(
        value=value,
        result_type=_TIER_BY_VALUE[value],
        label=_LABEL_BY_VALUE[value],
    )


def outcome_type_for_dice(result_type: DiceResultType) -> OutcomeType:
    """DiceResultType and OutcomeType mirror each other — explicit to keep
    the two types decoupled."""
    return {
        DiceResultType.TRIUMPH: OutcomeType.TRIUMPH,
        DiceResultType.MIXED: OutcomeType.MIXED,
        DiceResultType.PERIL: OutcomeType.PERIL,
    }[result_type]
