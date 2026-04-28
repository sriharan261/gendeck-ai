# 11. Game Engine

> [!note] **Section 11 of 17** · [↑ Index](00_README.md) · [← 10. Card Generation Pipeline](10_generation_pipeline.md) · [12. REST API →](12_rest_api.md)

---

## 11.1 Philosophy

The Game Engine is the deterministic heart of DeckGen RPG. Dice rolls, SP accounting, phase transitions, deck draws, and AI-companion turn mechanics are all pure Python logic — no LLM involvement at all. The LLM is called at exactly three named seams: per-human-turn narrative (one call per commit), per-round AI reactions (one call per round producing three lines at once), and victory narrative (one call on game end).

Every mutation to game state goes through an engine function. Route handlers do not touch `Player.story_points`, do not pop cards from the deck, do not advance turn numbers. They call `roll_dice(game_id, user_id)` and `commit_turn(game_id, user_id)` and receive updated `GameState`; the engine owns everything else. This enforces the invariants that would otherwise drift — dice always match the current pending roll, SP changes match the outcome actually selected, phase transitions are legal.

The engine lives in `backend/src/deckgen/engine/`:
- `engine/game.py` — public API, turn loop, win condition
- `engine/dice.py` — d6 + outcome mapping
- `engine/ai_turn.py` — AI companion turn execution + batched reaction call
- `engine/chapters.py` — chapter progression
- `engine/narrative.py` — the three LLM seams (per-turn, batched AI reactions, victory)
- `engine/persistence.py` — load/save `GameState` from/to Postgres rows

Nothing outside `engine/` imports from any of these except via `engine/game.py`'s public functions.

## 11.2 Engine module surface

Four public functions. Nothing else is exposed from `engine/game.py`.

```python
# engine/game.py — public API

async def roll_dice(db: AsyncSession, game_id: UUID, user_id: UUID) -> DiceRoll:
    """Roll d6 for the human's turn. Phase must be 'roll' and the current
    player must be the human and the requesting user must own the game."""

async def commit_turn(db: AsyncSession, game_id: UUID, user_id: UUID) -> EndTurnResponse:
    """Commit the human's turn using the pending dice, draw a card, award SP,
    generate narrative. Then run the AI companions' round. Check win condition.
    Returns the human event, AI events, and updated game state."""

async def load_game_for_user(db: AsyncSession, game_id: UUID, user_id: UUID) -> GameState:
    """Load a game for read access. Verifies ownership. Raises 404 if missing,
    403 if not owner."""

async def new_game_state_for_player(
    game_row: Game,
    player_name: str,
    player_class: PlayerClass,
) -> GameState:
    """Build a fresh GameState from a generated game row for the first time.
    Called by the generation pipeline after deck+companion generation completes.
    The pipeline constructs the players; this function is a thin helper that
    assembles the in-memory shape."""
```

## 11.3 Phase machine

```
┌─────────┐   roll_dice   ┌─────────┐   commit_turn    ┌──────────────┐
│  ROLL   │ ────────────▶ │  CARD   │ ───────────────▶ │ AI_THINKING  │
└─────────┘               └─────────┘                  └──────┬───────┘
     ▲                                                        │
     │                  all AI turns resolved                 │
     │                                                        ▼
     │                    round_number += 1           ┌──────────────┐
     │                                                │  AI_THINKING │
     └────────────────────────────────────────────────┤  (internal,  │
                                                      │  synchronous)│
                                                      └──────┬───────┘
                                                             │
                                                  no winner? │  winner?
                                                             ▼
                                                      ┌─────────┐
                                                      │  ENDED  │
                                                      └─────────┘
```

**Guards** — who may act in which phase:
- `ROLL`: only the human (current player index 0) via `roll_dice`. No one else can mutate.
- `CARD`: only the human via `commit_turn`. Dice roll must be present in `pending_dice_json`.
- `AI_THINKING`: no external action accepted. `commit_turn` internally walks through AI turns before returning. From the client's perspective this phase is transient — by the time the HTTP response returns, the phase is back to `ROLL` or now `ENDED`.
- `ENDED`: no actions accepted. Reads still work.

**Invariants enforced at phase entry:**
- Entering `CARD` requires non-null `pending_dice`.
- Entering `ROLL` requires null `pending_dice` (cleared on commit).
- Entering `ENDED` requires `winner_id` set.

Illegal transitions (wrong phase, wrong player) raise `HTTPException(409, "invalid_state")`. Client hits a refresh to reconcile.

## 11.4 Dice and outcome mapping

```python
# engine/dice.py

import random
from deckgen.schemas.game import DiceRoll, DiceResultType

# d6 → outcome tier. Base-game ratio: 5-6 triumph, 3-4 mixed, 1-2 peril.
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
    """DiceResultType and OutcomeType mirror each other — this conversion
    is trivial but explicit to keep the two types decoupled."""
    return {
        DiceResultType.TRIUMPH: OutcomeType.TRIUMPH,
        DiceResultType.MIXED: OutcomeType.MIXED,
        DiceResultType.PERIL: OutcomeType.PERIL,
    }[result_type]
```

Dice rolling uses the module-level `random` by default — non-deterministic across runs. Tests inject a seeded `Random` for reproducibility. If v2 analytics wants replayable sessions, we'll seed per-game from a stored seed in the game row.

## 11.5 `roll_dice` implementation

```python
# engine/game.py

from sqlalchemy.ext.asyncio import AsyncSession
from deckgen.engine import dice, persistence
from deckgen.models.game import Game
from deckgen.schemas.game import GameState, DiceRoll, GamePhase


async def roll_dice(db: AsyncSession, game_id: UUID, user_id: UUID) -> DiceRoll:
    state = await persistence.load_game_state(db, game_id)
    _verify_owner(state, user_id)
    _require_phase(state, GamePhase.ROLL)
    _require_human_current(state)

    if state.status == GameStatus.ENDED:
        raise HTTPException(409, "Game has ended.")

    roll = dice.roll_d6()
    state.pending_dice = roll
    state.phase = GamePhase.CARD
    state.updated_at = datetime.now(timezone.utc)

    await persistence.save_game_state(db, state)  # single transaction
    return roll


def _verify_owner(state: GameState, user_id: UUID) -> None:
    if state.owner_user_id != user_id:
        raise HTTPException(403, "Not your game.")

def _require_phase(state: GameState, expected: GamePhase) -> None:
    if state.phase != expected:
        raise HTTPException(409, f"Game not in {expected.value} phase.")

def _require_human_current(state: GameState) -> None:
    if state.current_player_index != 0:
        raise HTTPException(409, "Not your turn.")
    if not state.players[0].is_human:
        raise HTTPException(500, "Corrupt state: index 0 is not the human.")
```

Single round-trip: load, mutate, save. The SSE side of the app isn't involved for rolls — dice are instantaneous.

## 11.6 `commit_turn` implementation

The hot path. Persists the human's completed turn, runs the AI round synchronously, checks win condition, returns everything to the client.

```python
# engine/game.py

from deckgen.engine import ai_turn, chapters, narrative
from deckgen.engine.dice import outcome_type_for_dice


async def commit_turn(
    db: AsyncSession, game_id: UUID, user_id: UUID,
) -> EndTurnResponse:
    state = await persistence.load_game_state(db, game_id)
    _verify_owner(state, user_id)
    _require_phase(state, GamePhase.CARD)
    _require_human_current(state)
    if state.pending_dice is None:
        raise HTTPException(409, "No pending dice roll.")

    # --- Human's turn ---
    state.phase = GamePhase.AI_THINKING
    human_event = await _resolve_turn_for_player(
        state=state,
        player_index=0,
        dice_roll=state.pending_dice,
    )
    state.pending_dice = None
    state.turn_events.append(human_event)
    state.narrative_log.append(human_event.narrative)
    state.turn_number += 1

    # Check for human win before AI plays
    if _check_winner(state):
        await _finalize_ended(state)
        await persistence.save_game_state(db, state)
        return _build_response(state, human_event, ai_events=[])

    # --- AI round ---
    ai_events = await ai_turn.run_ai_round(state, human_event)
    for ev in ai_events:
        state.turn_events.append(ev)
        state.narrative_log.append(ev.narrative)
        state.turn_number += 1
        if _check_winner(state):
            break

    # --- End of round: advance round counter, maybe chapter ---
    state.round_number += 1
    state.current_player_index = 0
    if state.status != GameStatus.ENDED:
        chapters.maybe_advance_chapter(state)
        state.phase = GamePhase.ROLL

    if _check_winner(state):
        await _finalize_ended(state)

    await persistence.save_game_state(db, state)
    return _build_response(state, human_event, ai_events)


async def _resolve_turn_for_player(
    state: GameState,
    player_index: int,
    dice_roll: DiceRoll,
) -> TurnEvent:
    """Draw a card, pick the outcome matching the dice, award SP,
    generate narrative. Works for both human and AI players — the narrative
    call distinguishes on `is_human` to choose per-turn-narrative vs.
    inclusion in a batched AI-reactions call (handled separately in ai_turn)."""
    player = state.players[player_index]

    card = _draw_card(state)
    outcome_type = outcome_type_for_dice(dice_roll.result_type)
    outcome = _select_outcome(card, outcome_type)
    player.story_points += outcome.story_points
    player.last_outcome = outcome_type

    if player.is_human:
        narrative_text = await narrative.generate_for_human(
            player=player,
            card=card,
            outcome=outcome,
            chapter_title=state.chapter_title,
            recent_events=state.turn_events[-3:],
        )
    else:
        # AI turns use the card's built-in `consequence` as placeholder.
        # The batched reaction call in ai_turn.run_ai_round fills in the
        # in-character reaction line later and updates this event.
        narrative_text = outcome.consequence

    return TurnEvent(
        turn_number=state.turn_number,
        round_number=state.round_number,
        chapter=state.chapter,
        player_id=player.id,
        player_name=player.name,
        player_class=player.player_class,
        is_human=player.is_human,
        dice_roll=dice_roll,
        card_drawn=card,
        outcome=outcome,
        narrative=narrative_text,
        story_points_gained=outcome.story_points,
    )


def _select_outcome(card: GeneratedCard, outcome_type: OutcomeType) -> StoryOutcome:
    match outcome_type:
        case OutcomeType.TRIUMPH: return card.triumph
        case OutcomeType.MIXED:   return card.mixed
        case OutcomeType.PERIL:   return card.peril


def _draw_card(state: GameState) -> GeneratedCard:
    """Pop the top card from card_deck_order; reshuffle discard if empty."""
    if not state.card_deck_order:
        _reshuffle_discard(state)
    card_id = state.card_deck_order.pop(0)
    state.discard_pile.append(card_id)
    return _card_by_id(state.deck, card_id)


def _reshuffle_discard(state: GameState) -> None:
    """When the deck runs dry. Rare in practice — games typically end
    before the deck is exhausted — but possible with bad luck."""
    if not state.discard_pile:
        raise RuntimeError("Both deck and discard empty — impossible state.")
    shuffled = list(state.discard_pile)
    random.shuffle(shuffled)
    state.card_deck_order = shuffled
    state.discard_pile = []
    state.narrative_log.append("— the weave of fate unravels and re-forms —")


def _card_by_id(deck: GeneratedDeck, card_id: UUID) -> GeneratedCard:
    for card in deck.cards:
        if card.id == card_id:
            return card
    raise RuntimeError(f"Card {card_id} not in deck.")


def _build_response(
    state: GameState, human_event: TurnEvent, ai_events: list[TurnEvent],
) -> EndTurnResponse:
    return EndTurnResponse(
        human_event=human_event,
        ai_events=ai_events,
        new_state=game_state_to_response(state),
    )
```

## 11.7 AI round execution

```python
# engine/ai_turn.py

from deckgen.engine import dice, narrative
from deckgen.engine.game import _resolve_turn_for_player  # shared helper


async def run_ai_round(
    state: GameState,
    human_event: TurnEvent,
) -> list[TurnEvent]:
    """All three AI companions take their turns in sequence. After all
    three have resolved (dice, card, outcome, SP awarded), one batched
    LLM call generates three in-character reaction lines at once, which
    we write back into each event's `ai_dialogue` field.

    Returns the list of AI turn events in companion order."""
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

        # Check win mid-round; if an AI hit 50 SP, stop the round
        if state.players[ai_index].story_points >= 50:
            break

    # Batched reaction line for every AI event that actually happened
    if events:
        reactions = await narrative.generate_ai_round_reactions(
            human_event=human_event,
            ai_events=events,
            state=state,
        )
        for ev, line in zip(events, reactions):
            ev.ai_dialogue = line

    return events
```

**Shape of a batched reaction call.** Input: human's committed event + each AI's card/outcome pair. Output: list of exactly N strings (N = number of AI events this round, 1–3). Single LLM call regardless of N. See §11.11 for the full implementation.

**Cost accounting.** This is *the* place AI turns get their LLM cost. Each round costs one light-model call of ~500 input tokens, ~150 output tokens. At GPT-4o-mini rates, ~$0.0003 per round. Across a 15-round game: ~$0.005. Negligible.

## 11.8 Chapter progression

You chose chapter advances every 4 rounds (fixed cadence).

```python
# engine/chapters.py

from deckgen.schemas.game import GameState


CHAPTER_LENGTH_ROUNDS = 4


def maybe_advance_chapter(state: GameState) -> None:
    """Call at end of each round, before resetting current_player_index.
    Advances chapter if the new round_number crosses a chapter boundary."""
    expected_chapter = min(
        1 + (state.round_number - 1) // CHAPTER_LENGTH_ROUNDS,
        len(state.chapter_titles_json),  # clamp to titles available
    )

    if expected_chapter != state.chapter:
        state.chapter = expected_chapter
        # 1-indexed chapter → 0-indexed list
        state.chapter_title = state.chapter_titles_json[expected_chapter - 1]
        state.narrative_log.append(f"━━ Chapter {expected_chapter}: {state.chapter_title} ━━")
```

**Edge case — titles run out.** If `round_number` would place us in chapter 4 but we only have 3 titles, we `min()`-clamp to the last title. No new chapter event fires. Games rarely reach this; most end before round 15.

**v2 note.** When multiplayer lands, chapter cadence may want to be SP-milestone-driven instead (tension scales with progress, not turn count). Change is contained to this function.

## 11.9 Win-condition check

```python
# engine/game.py

WIN_THRESHOLD_SP = 50


def _check_winner(state: GameState) -> bool:
    """True if any player has reached the win threshold. Sets winner_id
    on the first such player found in index order (ties: lowest index wins,
    which is the human if tied, which is correct — human played first)."""
    for player in state.players:
        if player.story_points >= WIN_THRESHOLD_SP:
            state.winner_id = player.id
            return True
    return False


async def _finalize_ended(state: GameState) -> None:
    """Generate victory narrative, set terminal fields."""
    winner = next(p for p in state.players if p.id == state.winner_id)
    state.status = GameStatus.ENDED
    state.phase = GamePhase.ENDED
    state.updated_at = datetime.now(timezone.utc)
    state.narrative_log.append(
        await narrative.generate_victory(winner=winner, final_state=state)
    )
```

**Why tie-breaking is by player index.** A player crossing 50 SP during their turn wins immediately — the `_check_winner` call happens right after their turn resolves. The only way two players can be at ≥50 SP simultaneously is if the human didn't cross 50 this turn but an AI did (their reachable SP is higher than the human could have reached); by then `_check_winner` has already been called after the human's turn and returned False. When called after an AI's turn, only that AI is the new crosser — tie is impossible in practice, and the index-order check is a defensive fallback.

## 11.10 Deck-empty reshuffle

Already shown in `_draw_card` and `_reshuffle_discard` in §11.6. Noted separately because it's worth understanding as a rule:

- Reshuffle triggers only when `card_deck_order` is empty.
- The discard pile is shuffled fresh (Fisher-Yates via `random.shuffle`) — the engine does not preserve any play order.
- A single narrative-log entry ("— the weave of fate unravels and re-forms —") marks the reshuffle for the player. Client can style it differently.
- If both deck and discard are empty (theoretically impossible), the engine raises `RuntimeError` — indicates corrupt state. Game is marked failed on the next write; user sees an error screen.

## 11.11 Batched AI reactions

The `generate_ai_round_reactions` call that supplies the one-line in-character reaction for each AI companion's turn.

**Public function:**

```python
# engine/narrative.py

from deckgen.llm import client as llm_client
from deckgen.llm import prompts


class AIRoundReactions(BaseModel):
    """Exactly one reaction string per AI event passed in, in order."""
    reactions: list[str] = Field(..., min_length=1, max_length=3)

    @field_validator("reactions")
    @classmethod
    def each_reaction_bounded(cls, v: list[str]) -> list[str]:
        for r in v:
            if not (15 <= len(r) <= 280):
                raise ValueError(f"Reaction length out of bounds: {len(r)}")
        return v


async def generate_ai_round_reactions(
    human_event: TurnEvent,
    ai_events: list[TurnEvent],
    state: GameState,
) -> list[str]:
    """One LLM call produces all N reactions. If the call fails after retries,
    we don't fail the game — the turns already happened; we just use the card's
    `consequence` as the fallback reaction line."""
    try:
        async with llm_client._call_context("ai_round_reactions", model=llm_client.MODEL_LIGHT) as ctx:
            result = await asyncio.wait_for(
                llm_client._light.chat.completions.create(
                    model=llm_client.MODEL_LIGHT,
                    response_model=AIRoundReactions,
                    messages=[{
                        "role": "user",
                        "content": prompts.render(
                            "ai_round_reactions",
                            human_event=human_event,
                            ai_events=ai_events,
                            chapter_title=state.chapter_title,
                        ),
                    }],
                    max_retries=settings.LLM_MAX_RETRIES,
                ),
                timeout=settings.LLM_TIMEOUT_NARRATIVE_S,
            )
            ctx.record_tokens_and_cost()
        if len(result.reactions) != len(ai_events):
            raise ValueError("reaction count mismatch")
        return result.reactions
    except (asyncio.TimeoutError, LLMError, ValueError) as e:
        logger.warning("ai_reactions.fallback", error=str(e))
        # Fallback: use each card's consequence string as the "reaction"
        return [ev.outcome.consequence for ev in ai_events]
```

**Failure mode is different from the other three LLM seams.** Deck generation, companion generation, per-turn narrative, and victory narrative all fail the game on LLM error — because without them, the user has nothing to read. AI reactions are *enhancement* — each card already has a `consequence` string that works as a reaction on its own. If the batched call fails, we downgrade gracefully to the consequence strings rather than crashing the game mid-play.

**Fifth prompt template** — `prompts/ai_round_reactions.j2` — joins the four from §5.9. Renders with `{{ human_event }}`, `{{ ai_events }}`, `{{ chapter_title }}`.

## 11.12 Human class via AI suggestion (resolving §10 stub)

Per your call: the human's `player_class` is suggested by the AI based on the theme, folded into the companion-generation call.

**Schema update:**

```python
# schemas/companion.py — extend existing

class GeneratedCompanionSet(BaseModel):
    companions: list[GeneratedCompanion] = Field(..., min_length=3, max_length=3)
    suggested_human_class: PlayerClass = Field(
        ...,
        description="AI's suggested PlayerClass for the human, chosen to fit the theme.",
    )
```

**Prompt update.** `prompts/companion_generation.j2` adds a final instruction: "After the three companions, suggest one `PlayerClass` for the human player that fits this theme and complements the companion roles."

**Pipeline update.** In `_persist_and_complete` (§10.10), the stubbed `_pick_human_class` is replaced:

```python
# generation/pipeline.py — was stubbed in §10.10, resolved here

human = Player(
    id=uuid_v7(),
    name=game.display_player_name,
    player_class=companions.suggested_human_class,  # was _pick_human_class(...)
    story_points=0,
    is_human=True,
    avatar="🧙",
    personality=None,
)
```

**Fallback.** If the LLM returns a `suggested_human_class` value that isn't in the `PlayerClass` enum, Instructor's schema retry catches it. If retries exhaust, the companion-generation call fails entirely, which fails the pipeline (fail-whole). No special handling needed.

**Default theme path.** The default Forgotten Realm companions fixture includes a `suggested_human_class: "warrior"` field. Solo dev can edit this.

## 11.13 Save/load glue

The explicit Pydantic ↔ SQLAlchemy seam from §6.11, resolved concretely:

```python
# engine/persistence.py

from sqlalchemy import update, select, func
from deckgen.models.game import Game
from deckgen.models.turn import Turn
from deckgen.schemas.game import GameState, Player, TurnEvent, DiceRoll
from deckgen.schemas.card import GeneratedDeck


async def load_game_state(db: AsyncSession, game_id: UUID) -> GameState:
    game = await db.get_one(Game, game_id)
    turns = (await db.execute(
        select(Turn).where(Turn.game_id == game_id).order_by(Turn.turn_number)
    )).scalars().all()
    return _state_from_rows(game, turns)


def _state_from_rows(game: Game, turns: list[Turn]) -> GameState:
    return GameState(
        id=game.id,
        owner_user_id=game.owner_user_id,
        status=GameStatus(game.status),
        phase=GamePhase(game.phase),
        theme_prompt=game.theme_prompt,
        theme_summary=game.theme_summary,
        deck=GeneratedDeck.model_validate(game.deck_json),
        companions=[],  # reconstructed from players_json; kept for API parity
        players=[Player.model_validate(p) for p in game.players_json],
        current_player_index=game.current_player_index,
        turn_number=game.turn_number,
        round_number=game.round_number,
        chapter=game.chapter,
        chapter_title=game.chapter_title,
        card_deck_order=[UUID(s) for s in game.card_deck_order_json],
        discard_pile=[UUID(s) for s in game.discard_pile_json],
        turn_events=[TurnEvent.model_validate(t.event_json) for t in turns],
        narrative_log=[],  # reconstructed lazily from turn_events' narrative fields
        pending_dice=(
            DiceRoll.model_validate(game.pending_dice_json) if game.pending_dice_json else None
        ),
        winner_id=game.winner_id,
        error_message=game.error_message,
        created_at=game.created_at,
        updated_at=game.updated_at,
    )


async def save_game_state(db: AsyncSession, state: GameState) -> None:
    """Persist a mutated GameState. Updates the games row in place, inserts
    any new turn events (those beyond the count already in the turns table).
    Wrapped in a single transaction."""
    async with db.begin():
        await db.execute(
            update(Game)
            .where(Game.id == state.id)
            .values(
                status=state.status.value,
                phase=state.phase.value,
                current_player_index=state.current_player_index,
                turn_number=state.turn_number,
                round_number=state.round_number,
                chapter=state.chapter,
                chapter_title=state.chapter_title,
                players_json=[p.model_dump(mode="json") for p in state.players],
                card_deck_order_json=[str(u) for u in state.card_deck_order],
                discard_pile_json=[str(u) for u in state.discard_pile],
                pending_dice_json=(
                    state.pending_dice.model_dump(mode="json") if state.pending_dice else None
                ),
                winner_id=state.winner_id,
                error_message=state.error_message,
                updated_at=datetime.now(timezone.utc),
            )
        )
        # Append new turn events
        existing_count = await db.scalar(
            select(func.count()).select_from(Turn).where(Turn.game_id == state.id)
        )
        for event in state.turn_events[existing_count:]:
            db.add(Turn(
                id=event.id,
                game_id=state.id,
                turn_number=event.turn_number,
                event_json=event.model_dump(mode="json"),
                occurred_at=event.occurred_at,
            ))
```

**Why not update `deck_json` on every save.** The deck doesn't mutate during play — only `card_deck_order`, `discard_pile`, and `players` change per turn. Not writing `deck_json` saves ~30KB of redundant JSONB marshalling per turn. If the deck ever genuinely changes mid-game (it shouldn't in v1), add it back explicitly.

## 11.14 Testing strategy

Engine tests live in `backend/tests/unit/` (fast, no I/O) and `backend/tests/integration/` (real DB + Redis, mocked LLM).

**Unit tests (`engine/dice.py`, pure logic):**
- `test_d6_values_map_to_expected_tiers` — every value 1–6 maps to the documented tier
- `test_seeded_rng_produces_reproducible_rolls` — same seed, same sequence

**Unit tests (game engine, with in-memory GameState, no DB):**
- `test_roll_dice_requires_roll_phase` — phase=CARD → 409
- `test_roll_dice_requires_human_current` — current_player_index=1 → 409
- `test_commit_turn_awards_triumph_sp_in_range_6_10`
- `test_commit_turn_awards_peril_sp_in_range_0_1`
- `test_deck_empty_triggers_reshuffle`
- `test_both_empty_raises_runtime_error`
- `test_chapter_advances_every_four_rounds`
- `test_chapter_clamps_to_last_title_when_exhausted`
- `test_winner_set_when_human_crosses_threshold`
- `test_winner_set_when_ai_crosses_threshold`
- `test_winner_tiebreak_prefers_lower_index`
- `test_ai_round_stops_immediately_on_ai_win`

**Integration tests (mock_llm, real DB + Redis):**
- `test_full_round_human_plus_three_ai_events_persist` — after commit_turn, DB has exactly 4 new turn rows
- `test_load_after_save_roundtrips_state` — save then load, assert equality on every field
- `test_phase_transitions_atomic` — concurrent roll_dice on same game; only one succeeds (row-level FOR UPDATE — covered by FastAPI session's implicit row lock on the UPDATE in save_game_state)
- `test_ai_reactions_fallback_on_llm_failure` — mock `generate_ai_round_reactions` to raise; assert game continues, reactions equal consequence strings

**Property-based tests (hypothesis):**
- `test_sp_conservation` — for any sequence of 100 legal actions, sum of SP gained == sum across all turn_events' story_points_gained
- `test_no_illegal_phase_transitions` — generate random action sequences; every action either legal (mutates) or rejected (409) — no silent misses

**Real-LLM smoke (opt-in):**
- `test_full_game_to_completion_with_real_llm` — play a default-theme game to 50 SP using `real_llm` fixture, assert victory narrative generated and game marked ENDED. ~$0.10 per run.


