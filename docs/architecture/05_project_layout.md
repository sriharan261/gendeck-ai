# 05. Project Layout

> [!note] **Section 5 of 17** · [↑ Index](00_README.md) · [← 04. System Architecture](04_architecture.md) · [06. Data Models (Pydantic) →](06_data_models.md)

---

## 5.1 Top-level repo layout

Monorepo. One git repository, two deployable services, shared tooling at the root.

```
deckgen-rpg/
├── backend/                    # FastAPI service (Python)
├── frontend/                   # React SPA (Vite)
├── docker-compose.yml          # local dev orchestration (backend + frontend + postgres + redis)
├── Makefile                    # common dev commands
├── README.md                   # setup + quick reference
├── .env.example                # annotated template, committed
├── .env                        # real values, gitignored
├── .gitignore
├── .github/
│   └── workflows/
│       ├── backend-ci.yml      # pytest + lint on backend changes
│       └── frontend-ci.yml     # vitest + lint on frontend changes
└── LICENSE
```

**Clone-to-running in three commands:**
```
git clone <repo>
cp .env.example .env      # then edit with real keys
make dev                  # brings up backend + frontend + postgres + redis
```

## 5.2 Backend directory tree

```
backend/
├── pyproject.toml              # uv-managed, defines dependencies + tool config
├── uv.lock                     # committed lockfile
├── Dockerfile
├── alembic.ini                 # Alembic config
├── migrations/                 # Alembic migrations (see §7)
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
│       └── 0001_initial.py     # bootstraps all v1 tables
├── prompts/                    # Jinja2 templates, hot-reloaded in dev
│   ├── deck_generation.j2
│   ├── companion_generation.j2
│   ├── turn_narrative.j2
│   └── victory_narrative.j2
├── scripts/                    # one-off maintenance, not served by the API
│   ├── seed_default_theme.py   # populates the default Forgotten Realm cache entry
│   └── check_llm_budget.py     # inspects Redis budget counters
├── src/
│   └── deckgen/                # the actual Python package
│       ├── __init__.py
│       ├── main.py             # FastAPI app factory, startup/shutdown hooks
│       ├── config.py           # Pydantic Settings — env var parsing
│       ├── db.py               # SQLAlchemy async engine + session factory
│       ├── redis_client.py     # Redis async client singleton
│       ├── models/             # SQLAlchemy ORM models (Postgres rows)
│       │   ├── __init__.py
│       │   ├── user.py
│       │   ├── session.py
│       │   ├── game.py
│       │   ├── turn.py
│       │   └── magic_link.py
│       ├── schemas/            # Pydantic models (API + internal contracts)
│       │   ├── __init__.py
│       │   ├── theme.py        # ThemeInput, normalized theme
│       │   ├── card.py         # GeneratedCard, GeneratedDeck, StoryOutcome
│       │   ├── companion.py    # GeneratedCompanion
│       │   ├── game.py         # GameState, Player, DiceRoll, TurnEvent
│       │   └── api.py          # Request/Response models for routes
│       ├── llm/
│       │   ├── __init__.py
│       │   ├── client.py       # llm_client: LiteLLM + Instructor, retries, cost, streaming
│       │   ├── prompts.py      # Jinja2 template loader with dev hot-reload
│       │   └── cost.py         # cost accounting helpers
│       ├── generation/
│       │   ├── __init__.py
│       │   ├── pipeline.py     # orchestrates theme → deck → companion generation
│       │   ├── theme.py        # ThemeInput → normalized theme
│       │   ├── cache.py        # prompt-hash cache (Redis)
│       │   └── validation.py   # post-generation schema + content checks
│       ├── engine/
│       │   ├── __init__.py
│       │   ├── game.py         # turn loop, win condition, phase transitions
│       │   ├── dice.py         # d6, outcome tier mapping
│       │   ├── ai_turn.py      # deterministic AI companion turn execution
│       │   └── narrative.py    # per-turn narrative LLM call
│       ├── auth/
│       │   ├── __init__.py
│       │   ├── magic_link.py   # token generation, email send, verification
│       │   ├── session.py      # cookie issuance, session lookup, upgrade
│       │   └── dependencies.py # FastAPI deps: `current_user`, `require_auth`
│       ├── middleware/
│       │   ├── __init__.py
│       │   ├── cors.py
│       │   ├── request_id.py   # generate + propagate X-Request-Id
│       │   ├── rate_limit.py   # per-user + global + breaker
│       │   └── logging.py      # structlog setup
│       ├── routes/
│       │   ├── __init__.py
│       │   ├── auth.py         # /api/auth/*
│       │   ├── games.py        # /api/games/*
│       │   ├── stream.py       # SSE endpoints
│       │   └── health.py       # /health, /ready
│       └── email/
│           ├── __init__.py
│           └── resend.py       # magic link email via Resend
└── tests/
    ├── conftest.py             # shared fixtures: test db, test redis, test client
    ├── unit/
    │   ├── test_dice.py
    │   ├── test_engine.py
    │   ├── test_theme.py
    │   └── test_validation.py
    ├── integration/
    │   ├── test_generation_pipeline.py   # real LLM call, opt-in via env
    │   ├── test_auth_flow.py
    │   └── test_game_turn.py
    └── e2e/
        └── test_full_game.py             # end-to-end: generate deck → play to 50 SP
```

## 5.3 Backend module responsibility table

| File | Owns | Can import | Must NOT import |
|---|---|---|---|
| `main.py` | App factory, startup/shutdown wiring | everything below | nothing above (N/A — top) |
| `config.py` | Env var parsing, typed settings object | stdlib only | project modules |
| `db.py` | Async engine, session factory, transaction helpers | `config` | `models`, `routes`, `engine` |
| `redis_client.py` | Redis singleton, typed helpers | `config` | business logic |
| `models/*.py` | SQLAlchemy ORM row definitions | `db` | `routes`, `engine`, `schemas/api` |
| `schemas/*.py` | Pydantic validation shapes | stdlib, pydantic only | SQLAlchemy models, routes |
| `llm/client.py` | All LLM HTTP calls, retries, cost tracking, streaming | LiteLLM, Instructor, `schemas`, `config` | route handlers, engine, generation pipeline |
| `llm/prompts.py` | Jinja2 loader, template rendering, hot-reload | `config` | LLM libraries directly |
| `generation/pipeline.py` | Theme → deck orchestration | `llm/*`, `schemas/*`, `generation/cache` | HTTP layer |
| `generation/cache.py` | Redis-backed prompt-hash cache | `redis_client`, `schemas` | LLM libraries |
| `engine/game.py` | Turn logic, win condition | `models`, `schemas`, `engine/dice`, `engine/narrative` | LLM libraries directly, `routes` |
| `engine/narrative.py` | Per-turn narrative LLM call | `llm/client`, `schemas` | LLM libraries directly |
| `auth/*.py` | Magic link, session mgmt, FastAPI deps | `models`, `email`, `redis_client` | `engine`, `generation` |
| `middleware/rate_limit.py` | Per-user + global budgets + breaker | `redis_client`, `config` | business logic |
| `routes/*.py` | HTTP request/response, status codes, validation at boundary | `schemas`, `engine`, `generation`, `auth` | `models` directly (go through engine), LLM libraries directly |
| `email/resend.py` | Resend API calls | `config`, httpx | business logic |

**The cardinal rule:** nothing outside `llm/client.py` imports LiteLLM or Instructor. Nothing outside `models/` imports SQLAlchemy types. Route handlers are thin — they parse, call one engine/pipeline function, shape a response.

## 5.4 Frontend directory tree

```
frontend/
├── package.json                # pnpm-managed
├── pnpm-lock.yaml              # committed lockfile
├── vite.config.ts
├── tsconfig.json
├── index.html
├── Dockerfile
├── public/
│   ├── favicon.svg
│   ├── logo.svg
│   └── fonts/                  # Cinzel, Crimson Text, etc.
└── src/
    ├── main.tsx                # app entry, React root
    ├── App.tsx                 # top-level router + layout
    ├── env.ts                  # typed env var access (VITE_API_BASE_URL, etc.)
    ├── api/                    # ONLY place fetch() happens
    │   ├── client.ts           # fetch wrapper: credentials, error handling, request IDs
    │   ├── auth.ts             # login, logout, me
    │   ├── games.ts            # create, get, roll, commit
    │   └── stream.ts           # SSE connection for deck streaming
    ├── store/
    │   ├── auth.ts             # Zustand: current user, login state
    │   ├── game.ts             # Zustand: active game state
    │   └── generation.ts       # Zustand: streaming cards, progress
    ├── hooks/
    │   ├── useAuth.ts
    │   ├── useGame.ts
    │   └── useDeckStream.ts    # SSE subscription lifecycle
    ├── screens/
    │   ├── Landing.tsx         # welcome, login CTA, resume-game CTA
    │   ├── Login.tsx           # magic link request + confirmation
    │   ├── PromptEntry.tsx     # freeform textarea + optional structured fields
    │   ├── Generating.tsx      # loading screen, streams cards in
    │   ├── Game.tsx            # main play screen (four seats, center card, chronicle)
    │   └── Victory.tsx         # end-game summary
    ├── components/
    │   ├── Card.tsx            # one story card
    │   ├── Die.tsx             # animated d6
    │   ├── Seat.tsx            # player seat (human or AI)
    │   ├── Chronicle.tsx       # scrolling narrative log
    │   ├── ProgressBar.tsx     # SP toward 50
    │   ├── Button.tsx
    │   └── ErrorBoundary.tsx
    ├── styles/
    │   ├── tokens.css          # CSS custom properties (colors, fonts, spacing)
    │   └── global.css
    └── types/
        └── api.ts              # TypeScript types mirroring backend schemas/api.py
```

## 5.5 Frontend module responsibility table

| File | Owns | Can import | Must NOT import |
|---|---|---|---|
| `api/client.ts` | `fetch` wrapper, CORS credentials, error shape | `env` | React, stores, components |
| `api/*.ts` (endpoints) | One function per endpoint, typed request/response | `api/client`, `types/api` | React |
| `store/*.ts` | Zustand slices, actions | `api/*`, `types/api` | React components |
| `hooks/*.ts` | Component-facing data hooks, lifecycle glue | `store/*`, `api/*`, React | nothing component-specific |
| `screens/*.tsx` | One route-level screen each | hooks, components, stores (read only) | `api/*` directly (go through hooks/stores), `fetch` |
| `components/*.tsx` | Presentational pieces, reusable | `types/api`, other components | stores (take props instead), `api/*`, `fetch` |
| `types/api.ts` | TypeScript mirrors of backend `schemas/api.py` | nothing | anything |

**The cardinal rule:** components don't call `fetch`, screens don't call `fetch`, hooks call stores or `api/*`, and `api/client.ts` is the only file in the entire frontend that touches `fetch` directly.

## 5.6 Root tooling files

**Makefile** — single-entry-point for common tasks:

```
make dev            # docker-compose up: backend + frontend + postgres + redis
make dev-backend    # just the backend (assumes pg + redis already running)
make dev-frontend   # just the frontend (vite dev server)
make test           # runs pytest + vitest
make test-backend
make test-frontend
make lint           # ruff + eslint
make format         # ruff format + prettier
make migrate        # alembic upgrade head
make migration name="add_foo"   # alembic revision --autogenerate
make seed           # runs backend/scripts/seed_default_theme.py
make build          # docker build both images
```

**.env.example** — every env var the app reads, annotated:

```
# ---- Database ----
DATABASE_URL=postgresql+asyncpg://deckgen:deckgen@localhost:5432/deckgen
REDIS_URL=redis://localhost:6379/0

# ---- Auth ----
SESSION_SECRET=change-me-to-32-random-bytes
SESSION_COOKIE_NAME=deckgen_session
SESSION_TTL_DAYS=30

# ---- CORS ----
ALLOWED_ORIGINS=http://localhost:5173

# ---- LLM ----
LLM_PROVIDER=anthropic            # any LiteLLM-supported provider string
LLM_MODEL=claude-3-5-sonnet-20241022
LLM_API_KEY=sk-...
DAILY_LLM_BUDGET_USD=10

# ---- Rate limits ----
RL_DECKS_PER_USER_PER_DAY=10
RL_NARRATIVES_PER_USER_PER_DAY=500

# ---- Email (Resend) ----
RESEND_API_KEY=re_...
MAGIC_LINK_FROM_EMAIL=noreply@deckgen.example
MAGIC_LINK_BASE_URL=http://localhost:5173/auth/verify

# ---- App ----
ENV=development                   # development | staging | production
LOG_LEVEL=INFO
```

**README.md** outline:
1. What DeckGen RPG is (one paragraph)
2. Prerequisites (Docker, `uv`, `pnpm`, a Resend account, an LLM API key)
3. Quick start (`git clone` → `cp .env.example .env` → `make dev`)
4. Architecture overview (link to this spec)
5. Common workflows (running tests, writing a migration, editing a prompt)
6. Deployment notes (link to §14)

## 5.7 Naming conventions

| Thing | Convention | Example |
|---|---|---|
| Python file | `snake_case.py` | `generation_pipeline.py` |
| Python class | `PascalCase` | `GeneratedDeck` |
| Python function | `snake_case` | `generate_deck` |
| Pydantic request/response at API boundary | ends in `Request` / `Response` | `CreateGameRequest`, `GameStateResponse` |
| SQLAlchemy model | `PascalCase` singular | `User`, `Game`, `Turn` |
| Postgres table | `snake_case` plural | `users`, `games`, `turns` |
| Alembic migration | `NNNN_descriptive_name.py` | `0001_initial.py`, `0002_add_is_admin.py` |
| Route handler function | `verb_noun` | `create_game`, `get_current_user` |
| React component file | `PascalCase.tsx` | `Card.tsx`, `ErrorBoundary.tsx` |
| Zustand store file | `camelCase.ts` | `auth.ts`, `game.ts` |
| React hook | `useSomething` | `useDeckStream.ts` |
| CSS custom property | `--kebab-case` | `--color-gold-bright` |
| Env var | `UPPER_SNAKE_CASE` | `DAILY_LLM_BUDGET_USD` |
| Redis key | `colon:separated:segments` | `session:abc123`, `rl:user:42:deck:2026-04-21` |
| Jinja prompt template | `<purpose>.j2` | `deck_generation.j2` |

## 5.8 Import rules (cardinal rules, enforced in code review)

**Backend:**
1. **`llm_client` is the only LLM entry point.** `from litellm import ...` and `import instructor` appear nowhere else.
2. **Route handlers never touch SQLAlchemy models directly.** They call engine/pipeline functions which own DB access.
3. **Engines never call route-handler code.** One-way dependency: routes → engines → models.
4. **Schemas are framework-agnostic.** Pydantic only; no SQLAlchemy imports, no LiteLLM types.
5. **Middleware talks to Redis, not Postgres.** Auth lookups that need durability go through `auth/session.py`, not directly in middleware.
6. **Prompts are never inlined in Python code.** They always come from `prompts/*.j2` via `llm/prompts.py`.

**Frontend:**
1. **`api/client.ts` is the only file that calls `fetch`.** Every endpoint file in `api/` uses this wrapper.
2. **Components don't call `api/*` directly.** They use hooks, which use stores, which call `api/*`.
3. **Screens own routing and layout; components own presentation.** Screens can read stores; components take props.
4. **No TypeScript `any`.** Use `unknown` + narrowing if the type is genuinely not known yet.
5. **Types in `types/api.ts` mirror `backend/src/deckgen/schemas/api.py` exactly.** Any change there requires a matching change here — ideally via a codegen step later, manual for v1.

## 5.9 `prompts/` directory specifics

Four files, Jinja2 templating:

```
backend/prompts/
├── deck_generation.j2
├── companion_generation.j2
├── turn_narrative.j2
└── victory_narrative.j2
```

**Template shape.** Each template contains the full prompt including system-level instructions and few-shot examples. Placeholders:
- `deck_generation.j2` uses `{{ theme }}`, `{{ tone }}`, `{{ motifs }}`, `{{ card_distribution }}`
- `companion_generation.j2` uses `{{ theme }}`, `{{ tone }}`
- `turn_narrative.j2` uses `{{ player_name }}`, `{{ player_class }}`, `{{ card_name }}`, `{{ outcome_type }}`, `{{ outcome_text }}`, `{{ consequence }}`, `{{ chapter }}`
- `victory_narrative.j2` uses `{{ winner_name }}`, `{{ final_score }}`, `{{ chapter }}`

**Loader (`llm/prompts.py`):**
- At module load, walks `backend/prompts/`, registers each `.j2` file with a Jinja2 `Environment` using `FileSystemLoader`.
- Exposes `render(name: str, **context) -> str`. E.g., `prompts.render("deck_generation", theme="cyberpunk", tone="gritty", ...)`.
- **Hot-reload in dev:** when `ENV=development`, the `Environment` is configured with `auto_reload=True` so changes to `.j2` files are picked up without restarting the server. In production, `auto_reload=False` and templates are compiled once at startup.

**Review discipline:** prompt changes go through PR like any code. Diffs are small and readable because they're plain text.

## 5.10 Test directory layout

```
backend/tests/
├── conftest.py              # shared fixtures
├── unit/                    # fast, no I/O, <50ms each
├── integration/             # real Postgres + Redis, possibly real LLM (opt-in)
└── e2e/                     # full flow through the API
```

**Fixtures (`conftest.py`):**
- `test_db` — spins up a throwaway Postgres via testcontainers, runs migrations, yields a session, rolls back after each test.
- `test_redis` — throwaway Redis via testcontainers, flushed between tests.
- `test_client` — FastAPI `TestClient` wired to the test db and redis.
- `mock_llm` — replaces `llm/client.py` calls with deterministic canned responses by default.
- `real_llm` — opt-in fixture (gated on `RUN_LLM_TESTS=1`) that uses the actual provider. Integration + e2e tests use `mock_llm` by default and `real_llm` when explicitly requested.

**Frontend (`frontend/src/**/*.test.ts(x)`):**
- Vitest + React Testing Library.
- Co-located with the code (no separate `tests/` directory on the frontend — component-next-to-its-test is standard Vite).
- MSW (Mock Service Worker) to stub `api/*` calls.

## 5.11 Things NOT in the repo

**Gitignored:**
- `.env` (secrets)
- `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.ruff_cache/`, `.mypy_cache/`
- `node_modules/`, `.vite/`, `dist/`, `build/`
- `*.log`
- `.coverage`, `htmlcov/`
- IDE folders: `.vscode/`, `.idea/`
- OS crud: `.DS_Store`, `Thumbs.db`
- `uv.lock` and `pnpm-lock.yaml` are NOT gitignored — lockfiles are committed.

**Not in the repo at all:**
- No `TODO.md`, no personal scratchpad files
- No committed database dumps or fixtures with real user data
- No committed API keys under any filename
- No binaries except in `frontend/public/` (logos, fonts)

`.env.example` is committed and annotated; `.env` is gitignored.


