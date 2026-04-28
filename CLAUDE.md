# DeckGen RPG — Claude Code Control File

> This file is read automatically by Claude Code on every session start.
> It is the single source of truth for build order, file conventions, and
> how to reference the spec during implementation.

---

## What we are building

**DeckGen RPG v1** — a single-player narrative card game.

- Player submits a theme prompt → AI generates a themed 24–30 card deck
- Deck is played as a turn-based dice-and-cards game (d6, 3 tiers, 50 SP win)
- 1 human player + 3 AI companions, played through 3 chapters
- FastAPI backend + React SPA frontend + Postgres + Redis

Full spec lives in `docs/`. Read the relevant doc section before implementing anything.

---

## How to read the docs

The `docs/` folder is split by concern. **Never read the full spec in one go.**
Load only the file relevant to what you are currently building.

```
docs/
├── orientation/        ← Read first, once
│   ├── 01_overview.md
│   ├── 02_non_goals.md
│   └── 03_tech_stack.md
├── architecture/       ← Read before writing any file
│   ├── 04_architecture.md
│   └── 05_project_layout.md
├── data/               ← Contracts every other module depends on
│   ├── 06_data_models.md
│   └── 07_database_schema.md
├── backend/            ← One file per backend concern
│   ├── 08_auth_and_sessions.md
│   ├── 09_llm_integration.md
│   ├── 10_generation_pipeline.md
│   ├── 11_game_engine.md
│   └── 12_rest_api.md
├── frontend/
│   └── 13_frontend.md
├── operations/
│   ├── 14_deployment_and_ops.md
│   └── 15_acceptance_and_tests.md
└── reference/          ← Consult as needed, not sequentially
    ├── 16_v2_roadmap.md
    └── 17_prompt_templates.md
```

---

## Build order (13 rounds)

Complete rounds in order. Do not skip ahead.
After each round: run the verification command before starting the next.

| Round | Read | Build |
|-------|------|-------|
| **R01** Scaffold | `docs/architecture/05_project_layout.md` | Directory tree, empty files, Makefile, .gitignore, .env.example |
| **R02** Backend base | `docs/orientation/03_tech_stack.md` + `docs/data/06_data_models.md` | pyproject.toml, config.py, all Pydantic schemas |
| **R03** Database | `docs/data/07_database_schema.md` | SQLAlchemy models, db.py, redis_client.py, Alembic migration |
| **R04** Prompts | `docs/reference/17_prompt_templates.md` | All 5 Jinja2 templates + prompts.py loader |
| **R05** LLM layer | `docs/backend/09_llm_integration.md` | llm/errors.py, cost.py, breakers.py, client.py, generation/cache.py |
| **R06** Generation | `docs/backend/10_generation_pipeline.md` | generation/pipeline.py + fixture JSON files |
| **R07** Game engine | `docs/backend/11_game_engine.md` | engine/dice.py, chapters.py, narrative.py, persistence.py, ai_turn.py, game.py |
| **R08** Auth | `docs/backend/08_auth_and_sessions.md` | email/resend.py, auth/magic_link.py, session.py, dependencies.py |
| **R09** API routes | `docs/backend/12_rest_api.md` | middleware/*.py, exception_handlers.py, all routes/*.py, main.py |
| **R10** Docker | `docs/operations/14_deployment_and_ops.md` | Dockerfiles, docker-compose.yml, Caddyfile, nginx.conf |
| **R11** FE stores | `docs/frontend/13_frontend.md` §13.1–13.6 | package.json, tsconfig, types/api.ts, api/*.ts, store/*.ts, hooks/*.ts |
| **R12** FE screens | `docs/frontend/13_frontend.md` §13.7–13.12 | tokens.css, all components/*.tsx, all screens/*.tsx, App.tsx |
| **R13** Tests | `docs/operations/15_acceptance_and_tests.md` | backend/tests/, frontend/src/__tests__/ |

---

## Verification commands (run after every round)

```bash
# After any backend round
cd backend && uv run python -c "from deckgen.main import app; print('Backend OK')"

# After any frontend round
cd frontend && pnpm tsc --noEmit && echo "Frontend OK"

# After R03 (database)
cd backend && uv run alembic check && echo "Migrations OK"

# After R10 (docker)
docker compose config --quiet && echo "Compose OK"

# Full backend test suite
cd backend && uv run pytest tests/unit/ -q

# Full frontend test suite
cd frontend && pnpm vitest run
```

---

## Absolute rules (never break these)

1. **One source of truth.** If a schema is defined in `docs/data/06_data_models.md`, implement it exactly — field names, types, validators, all. Do not invent alternatives.
2. **`llm/client.py` is the only LLM caller.** No other file imports LiteLLM or Instructor.
3. **`api/client.ts` is the only `fetch` caller.** No other frontend file calls fetch directly.
4. **Pydantic validates every boundary.** Request body in → Pydantic. LLM output → Pydantic via Instructor. DB row out → Pydantic.
5. **No secrets in code.** All secrets are env vars. All env vars are in `.env.example` with placeholder values.
6. **UUID v7 everywhere.** Use the `uuid_v7()` helper from `schemas/ids.py` for all ID generation.
7. **StrEnum lowercase.** All enum string values are lowercase (`card_type: "encounter"`, not `"ENCOUNTER"`).
8. **Do not implement v2 features.** If a doc section mentions a v2 hook, note it with a `# TODO(v2)` comment and move on. Do not build it.

---

## When something is unclear

1. First: check the relevant `docs/` file — the answer is almost always there.
2. Second: check `docs/data/06_data_models.md` — schemas define the contract.
3. Third: check `docs/architecture/04_architecture.md` — it shows how components connect.
4. If still unclear: implement the simpler of two options and add a `# CLARIFY:` comment explaining the ambiguity.

Never guess at a schema field name or type. Check `06_data_models.md` first.

---

## Key constants (quick reference)

| Constant | Value |
|----------|-------|
| Win threshold | 50 story points |
| Triumph SP range | 6–10 |
| Mixed SP range | 2–5 |
| Peril SP range | 0–1 |
| Cards per deck | 24–30 |
| AI companions | 3 |
| Chapters per game | 3 |
| Chapter advance cadence | Every 4 rounds |
| d6 triumph | Roll 5–6 |
| d6 mixed | Roll 3–4 |
| d6 peril | Roll 1–2 |
| Max legendary cards | ≤ 1 in 6 (≈16%) |
| Deck cache TTL | 30 days |
| Magic link expiry | 60 minutes |
| Session TTL | 30 days (sliding) |
| LLM heavy model | `openai/gpt-4o` |
| LLM light model | `openai/gpt-4o-mini` |
| Deck generation timeout | 45s |
| Turn narrative timeout | 15s |
| Daily LLM budget default | $10 USD |

---

## Env vars required before first run

Minimum set to get `make dev` working:

```bash
LLM_API_KEY=sk-...          # OpenAI key
RESEND_API_KEY=re_...       # Resend key (for magic-link email)
SESSION_SECRET=<64-char-random-string>
```

Generate `SESSION_SECRET`:
```bash
openssl rand -hex 32
```

Everything else has safe defaults in `.env.example`.
