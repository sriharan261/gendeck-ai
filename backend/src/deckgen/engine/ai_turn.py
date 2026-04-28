"""AI companion turn execution.

All three AI companions take their turns in sequence, then one batched LLM
call writes in-character reaction lines back into each event's ai_dialogue.
"""

from deckgen.engine import dice, narrative
from deckgen.schemas.game import GameState, TurnEvent

WIN_THRESHOLD_SP = 50


async def run_ai_round(
    state: GameState,
    human_event: TurnEvent,
) -> list[TurnEvent]:
    """Run turns for all three AI companions in sequence. After all turns
    resolve, one batched LLM call fills in reaction lines.

    Stops early if an AI companion hits WIN_THRESHOLD_SP mid-round."""
    # Import here to avoid circular import (ai_turn ← game ← ai_turn)
    from deckgen.engine.game import _resolve_turn_for_player

    events: list[TurnEvent] = []

    for ai_index in (1, 2, 3):
        state.current_player_index = ai_index
        ai_dice = dice.roll_d6()
        event = await _resolve_turn_for_player(
            state=state,
            player_index=ai_index,
            dice_roll=ai_dice,
        )
        events.append(event)

        if state.players[ai_index].story_points >= WIN_THRESHOLD_SP:
            break

    # Batched reaction line — degrades gracefully on LLM failure
    if events:
        reactions = await narrative.generate_ai_round_reactions(
            human_event=human_event,
            ai_events=events,
            state=state,
        )
        for ev, line in zip(events, reactions):
            ev.ai_dialogue = line

    return events
