# 17. Appendix: Prompt Templates

> [!note] **Section 17 of 17** · [↑ Index](00_README.md) · [← 16. v2 Roadmap & Extension Points](16_v2_roadmap.md) · _(last section)_

---

## 17.1 Philosophy and file layout

All prompts in DeckGen RPG v1 live as Jinja2 templates in `backend/prompts/*.j2`. Five files, one per LLM call type. Loaded by `llm/prompts.py` (§9.9) at startup, hot-reloaded in dev.

```
backend/prompts/
├── deck_generation.j2           # 1 call per game (cache miss)
├── companion_generation.j2      # 1 call per game
├── turn_narrative.j2            # 1 call per human turn
├── victory_narrative.j2         # 1 call per game end
└── ai_round_reactions.j2        # 1 call per round (in addition to the above)
```

Prompts are code artifacts, not configuration. They ship in source control, they PR-review, they version. A prompt change is a code change; rationale goes in the commit message.

**Local iteration:** set `LLM_CACHE_BYPASS=1` in `.env` and edit a template. With `ENV=development`, Jinja2's `auto_reload=True` picks up changes without restarting the server. Trigger a generation, inspect the output, iterate. Reset the env flag when done.

**A/B testing locally without a framework:** keep two versions of a template on different branches; switch branches, regenerate, diff the outputs. When one version wins, merge. v2 may add a proper prompt-eval harness; v1 does not.

## 17.2 Prompt design principles

Every template in this codebase observes the same five principles:

1. **Structure is enforced by the Pydantic schema, not by the prompt.** The prompt describes intent ("a card that feels like [something]"); the schema defines shape (required fields, enum values, length bounds). Instructor's retry loop handles schema drift automatically. This means prompts stay short and human-readable.
2. **Few-shot examples only where meaningful.** `deck_generation.j2` includes one example card; the rest have none. Adding examples doubles prompt length — only justified when the output has tacit style dimensions that can't be captured by schema or instruction prose alone.
3. **No Chain-of-Thought scaffolding.** No "think step by step," no "first plan then write." Instructor's typed output is itself a structured-thinking prompt; extra scaffolding degrades rather than helps on modern models.
4. **No safety framing in the prompt.** Providers already have robust moderation. Adding our own "don't generate harmful content" language is pure token-tax in v1. Content moderation is explicitly a v2 item (§16.6).
5. **Every prompt is one shot — no system/user distinction.** Instructor sends `[{"role": "user", "content": <rendered template>}]`. Keeping it simple; modern models handle mixed-content user messages fine.

A sixth unwritten principle: **prompts are iterated on, not designed**. Every template below is a starting point. Real quality comes from the dozen rounds of tuning the solo dev will do after v1 launches and real user prompts land.

## 17.3 `deck_generation.j2`

**Rationale.** The load-bearing prompt. It produces a `GeneratedDeckEnvelope` (§10.6) — chapter titles, 18–40 cards, each with three tier-specific outcomes. One worked example is included because without it, card quality drifts into formulaic "your enemy does X, your ally does Y" patterns. The example anchors prose rhythm and outcome differentiation.

**Key knobs to tune:**
- Instruction to *vary subject matter within theme* — when this is weak, every card in a "haunted forest" deck is about trees.
- Instruction to *distribute card types organically* — without this, models produce 90% Encounter.
- SP ranges explicitly stated — models respect these when cited; quietly drift when not.
- Rarity guidance — without it, everything becomes legendary because it sounds more exciting.
- Chapter-title positioning — titles must reflect a narrative arc; placing the instruction after card generation in the prompt degrades arc quality.

**Known failure modes (all handled by retry):**
- Chapter titles get reused as card names (→ Pydantic's `unique_card_names` rejects).
- Peril outcomes get SP in the mixed range (→ `sp_matches_tier` rejects).
- Every card is the same `card_type` (→ `has_all_card_types` rejects).

**Verbatim:**

```jinja
You are a narrative designer creating a story-card deck for the tabletop RPG
DeckGen RPG. The player has provided a theme; your job is to produce a deck
that evokes it — not literally, but in atmosphere, imagery, and stakes.

Theme provided by the player:
  Prompt:  {{ theme.prompt }}
  {%- if theme.tone %}
  Tone:    {{ theme.tone }}
  {%- endif %}
  {%- if theme.motifs %}
  Motifs:  {{ theme.motifs | join(", ") }}
  {%- endif %}
  {%- if theme.setting %}
  Setting: {{ theme.setting }}
  {%- endif %}

Produce a deck with:
  1. A theme_summary — one sentence capturing the world's feel.
  2. Three chapter_titles — together they form a rising arc (beginning, middle,
     climax). Evocative, 2-5 words each, no subtitles.
  3. 24 to 30 cards.

Each card has:
  - A short evocative name (3-80 chars; not a sentence; no punctuation-as-flourish).
  - One card_type: discovery | encounter | mystery | prophecy | trial.
    Distribute these organically to fit the theme — if the theme is cozy,
    more discovery and mystery; if it's martial, more encounter and trial.
    All five types must appear at least once.
  - A rarity: common | rare | legendary.
    Most cards are common (roughly 65-75%). Rare for the memorable set pieces.
    Legendary is sparse — at most 1 in 6 cards — reserved for moments that
    would anchor a campaign.
  - An icon: one emoji that reads as the card's subject matter.
  - A scene_description: 50-400 chars. What the player encounters. Present
    tense, concrete nouns, no narration of the player's reaction.
  - Three outcomes — triumph, mixed, peril — each with:
      narrative_text (40-600 chars): what happens. Must differ meaningfully
        across the three tiers, not just in valence. A triumph should enable
        something; a mixed should cost something; a peril should haunt.
      story_points: triumph 6-10, mixed 2-5, peril 0-1. Stick to these ranges.
      consequence (10-200 chars): one-sentence summary the game will echo back
        as the player's "what I did last turn." Past tense, concise.

Vary subject matter within the theme. If the theme is "a haunted forest", do
not produce twelve variations of "you meet a ghost among trees." The forest
has people in it, objects in it, weather, time, sound, rot, memory, silence,
the absence of a thing that should be there, a letter that was never sent.

Here is one card to anchor style and rhythm (your deck should feel consistent
with this, but the subject matter must reflect the player's theme):

{
  "name": "The Cold Airlock",
  "card_type": "trial",
  "rarity": "rare",
  "icon": "🚪",
  "scene_description": "The outer airlock's telltale blinks amber. Its cycle began six hours ago and has not completed. Something is holding the door open from the other side.",
  "triumph": {
    "outcome_type": "triumph",
    "narrative_text": "You route emergency power through the maintenance port and override the lock by hand. The door slams shut with a weight you did not put into it, and the telltale turns steady green. Whatever was on the other side was not a shape you wanted names for.",
    "story_points": 8,
    "consequence": "Airlock secured — the cold held at bay for another watch."
  },
  "mixed": {
    "outcome_type": "mixed",
    "narrative_text": "The door closes, but not before frost rimes the bulkhead four meters deep and your suit sings a thin note of warning. You are inside. The cold is inside with you, and it remembers the taste of air.",
    "story_points": 4,
    "consequence": "Airlock closed — but the cold took something with it."
  },
  "peril": {
    "outcome_type": "peril",
    "narrative_text": "The door will not close. It will never close again. Your ship has a new room now, one you did not design, and it extends farther than the hull allows.",
    "story_points": 0,
    "consequence": "Airlock lost — the ship speaks only in alarm now."
  }
}

Now produce the deck for the player's theme.
```

## 17.4 `companion_generation.j2`

**Rationale.** Produces three companions plus the `suggested_human_class` (§11.12). Personality is prose, not traits — models write flatter companions when forced into bullet-list trait schemas. Keeping it prose lets tonal nuance through. The `suggested_human_class` instruction is tacked on at the end because the model has already thought about the companion roles by then and can pick a complement.

**Key knobs:**
- *"Distinct silhouettes"* instruction — without it, all three companions are "stoic warrior" variants.
- Explicit class-role instruction — without it, models often pick three identical archetypes that happen to have different names.
- Length bounds on personality — without them, personality sometimes arrives as three paragraphs and other times as six words.

**Verbatim:**

```jinja
You are casting three AI companions for a player's story in the tabletop RPG
DeckGen RPG. The player provided this theme:

  Prompt:  {{ theme.prompt }}
  {%- if theme.tone %}
  Tone:    {{ theme.tone }}
  {%- endif %}
  {%- if theme.motifs %}
  Motifs:  {{ theme.motifs | join(", ") }}
  {%- endif %}
  {%- if theme.setting %}
  Setting: {{ theme.setting }}
  {%- endif %}

Produce exactly three companions. They should have distinct silhouettes — in
their class-roles, in their temperaments, and in how they speak. One grim,
one sharp, one soft is a classical balance but not a formula; let the theme
drive the set.

Each companion has:
  - name: short, thematic, 2-40 chars. Not "Character 1". Not "the Hero".
  - epithet: a title that captures their reputation. "the Ironhand", "of the
    Eighth Frequency", "who walks alone". 3-60 chars.
  - player_class: one of warrior, mage, rogue, healer, scholar, wanderer,
    soldier, mystic, outcast, artisan. Choose classes that fit the theme —
    a sci-fi horror setting should not have a "mage" unless that fits the
    world's rules. Pick three classes that cover different functional roles:
    one front-line, one supporting, one flexible.
  - avatar: one emoji that reads as the companion.
  - personality: 20-250 chars of prose. Short — these are strokes, not essays.
    Describe how they'd sound in a single line of dialogue, not their backstory.

After the three companions, choose a suggested_human_class for the player
themselves. It should complement the companion set — different role from
all three — and fit the theme. If the three companions are warrior/rogue/
healer, the human gets a mage or scholar. Use the same player_class enum.
```

## 17.5 `turn_narrative.j2`

**Rationale.** Short-form prose generation (80–1400 chars). Called once per human commit. The card already has `narrative_text` for the chosen outcome — the prompt's job is to dress it with the player's name, class voice, and chapter context. Recent events are passed in so the narrative can reference continuity ("still smarting from the wolf's bite of two turns past").

**Key knobs:**
- Length bounds stated explicitly ("2-4 paragraphs") — without, models produce either one-liners or essays.
- "Echo the card's narrative, don't replace it" — without this, models rewrite the card's narrative, losing the author's intent.
- Chapter title included — small but noticeable effect on tonal consistency across a session.

**Verbatim:**

```jinja
You are the voice of a narrative RPG describing a single turn. Write 2 to 4
short paragraphs — roughly 80 to 1400 characters total — in the second person
("you").

This turn:
  Player:   {{ player_name }} ({{ player_class }})
  Chapter:  {{ chapter }}
  Card:     {{ card_name }}
  Outcome:  {{ outcome_type }}

The card's outcome narrative (this is what happens — echo its spirit, don't
replace it):

  {{ outcome_text }}

In a sentence, the consequence that the story will carry forward:

  {{ consequence }}

Recent events for context (to help you reference continuity; you don't need
to call them out directly):

{{ recent_events }}

Write the narrative of this turn. Keep it grounded in the player's class and
in this chapter's tone. Do not summarize. Do not list. Tell what happens.
```

## 17.6 `victory_narrative.j2`

**Rationale.** Called once per game, at the moment someone hits 50 SP. Produces the closing chapter. Longer than per-turn narrative (5–10 sentences typical). The journey summary is passed in so the closing can reference actual events from the game, not generic "your adventure comes to an end" filler.

**Key knobs:**
- "The story closes a door" framing — without, models produce victory-laps that feel hollow. The instruction pushes for resolution that includes cost, consequence, and a future-trace.
- Winner name and class explicit — without them, the narrative sometimes generalizes to "the party," which is wrong (there's one winner).

**Verbatim:**

```jinja
You are closing the final chapter of a narrative RPG. A player has reached
the winning condition. Write 4 to 8 sentences of closing prose (400-1400
characters). Second person ("you").

Winner:       {{ winner_name }} ({{ winner_class }})
Final score:  {{ final_score }} story points
Final chapter title: {{ chapter }}

The journey, in broad strokes:

{{ journey }}

Write the closing. The story closes a door — name what is ended, what was
taken, what remains. Do not summarize the game. Do not list prior events.
Write as if this is the final paragraph of a novel the player just finished
living inside. Leave one small unanswered thing, a trace of what comes next,
so the ending breathes.
```

## 17.7 `ai_round_reactions.j2`

**Rationale.** Batched single-call generation of N reaction lines (N ∈ {1, 2, 3}) for the AI companions' turns in one round (§11.11). Tight length bound — 15–280 chars per line. Graceful-degradation fallback: if this call fails, the game uses each card's `consequence` string as the reaction (§11.11).

**Key knobs:**
- Explicit "in the voice of the companion" instruction — without, models produce indistinguishable lines.
- "Don't narrate the action, react to it" — without, lines become "Grimshaw swings his sword" instead of "Grimshaw grins and says nothing."
- Order preservation — explicit instruction to return reactions in the same order as the AI events provided, since the outer code `zip`s them back.

**Verbatim:**

```jinja
You are voicing the reactions of up to three AI companions who just took
their turns in a narrative RPG. The human player just played a turn; then
each companion played theirs. Your job is to produce one in-character
reaction line per companion, in the order they are listed.

The human player just experienced:

  {{ human_event.player_name }} ({{ human_event.player_class }})
  drew "{{ human_event.card_drawn.name }}", with outcome: {{ human_event.outcome.outcome_type }}
  consequence: {{ human_event.outcome.consequence }}

Here are the AI companions' turns, in order:

{% for ev in ai_events %}
  {{ loop.index }}. {{ ev.player_name }} ({{ ev.player_class }})
     drew "{{ ev.card_drawn.name }}", outcome: {{ ev.outcome.outcome_type }}
     consequence: {{ ev.outcome.consequence }}
{% endfor %}

Chapter: {{ chapter_title }}

Produce one reaction line per companion, in the same order. Each reaction is
15 to 280 characters. The reaction is not narration of the action — it is
what the companion says, thinks, or does to react. It may reference the
human's turn, their own turn, or both. It should sound like the companion,
not a narrator.

Return exactly {{ ai_events | length }} reactions, in order.
```

## 17.8 Prompt-iteration workflow

How the solo dev tunes a prompt during development.

**Setup once:**
```bash
# In .env
LLM_CACHE_BYPASS=1
ENV=development
```

**The iteration loop:**

1. **Edit the template** — open `backend/prompts/<name>.j2`, change something.
2. **Trigger generation** — from the running app, create a new game (for `deck_generation.j2` or `companion_generation.j2`), take a turn (for `turn_narrative.j2`), win a game (for `victory_narrative.j2`), or complete a round with AIs in it (for `ai_round_reactions.j2`).
3. **Inspect the output** — the generated content is visible in the UI and also in `games.deck_json` / `turns.event_json` in Postgres for structured review.
4. **Read the structured logs** — `docker compose logs backend | jq 'select(.event == "llm.call")'` shows every LLM call with its cost, duration, and request ID. Useful for tracking cost regressions as prompts lengthen.
5. **Git diff, commit when happy.** Include rationale in the commit message.

**Budget estimate for a full tuning pass** (changing `deck_generation.j2` meaningfully):
- ~10 test generations during iteration: ~$0.25
- Smoke test against the 4 canonical prompts (§15.6): ~$0.50
- Total: ~$0.75 per prompt-tuning session on the heaviest prompt.

**Regressions to watch for after a prompt change:**
- **Cost.** Longer prompts cost more per call. Check `cost_usd` in `llm.call` log events.
- **Retry rate.** Schema-validation retries show up as `pipeline.cache_miss` followed by multiple LLM calls for the same game. If one tuning pass made retries more common, the new prompt is fighting the schema.
- **Content drift.** Prompts are subtle — a word change can shift tone more than expected. Eye-review outputs against a known-good baseline before committing.

**What does NOT require a prompt-tuning pass:**
- Pydantic validator changes (§6.4) — these bind the schema, not the prompt. Changing validator bounds may need a prompt update if the model genuinely can't produce the new range, but often the prompt already respects the new bounds implicitly.
- Cache-key changes (§10.4) — affect cache hit rate, not content.
- Model swaps (`LLM_MODEL_HEAVY` env change) — prompts are designed portable; swapping from GPT-4o to Claude Sonnet 4.5 should produce comparable quality without prompt changes. Spot-check output quality manually after a swap.

