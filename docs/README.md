# DeckGen RPG — Spec Index

> Quick reference for Claude Code. Use this file to find which doc to read
> before implementing any module. Load only the file you need.

## Folder contract

Each subfolder = one concern. Read the file for that concern, implement,
verify, then move to the next. Never load multiple folders at once unless
explicitly instructed in CLAUDE.md.

---

## orientation/ — Read once at the start of the project

| File | Read when... |
|------|-------------|
| `01_overview.md` | You need to understand what DeckGen RPG v1 is and what it must accomplish |
| `02_non_goals.md` | You're unsure whether a feature or pattern is in scope for v1 |
| `03_tech_stack.md` | You need to know which library/tool to use and why |

---

## architecture/ — Read before creating any file or folder

| File | Read when... |
|------|-------------|
| `04_architecture.md` | You need to understand how the components connect — backend, frontend, Postgres, Redis, LLM |
| `05_project_layout.md` | You are setting up the folder structure, naming any file, or scaffolding the monorepo |

---

## data/ — The contracts every other module depends on

| File | Read when... |
|------|-------------|
| `06_data_models.md` | You need a Pydantic schema — card, companion, game state, theme, API request/response |
| `07_database_schema.md` | You need a table definition, column type, index, constraint, or Alembic migration |

> **Rule:** If you are unsure what a field is called or what type it has, check `06_data_models.md` first. Do not guess.

---

## backend/ — One file per backend concern

| File | Read when... |
|------|-------------|
| `08_auth_and_sessions.md` | Implementing anything in `auth/`, `email/`, session cookies, magic-link endpoints |
| `09_llm_integration.md` | Implementing `llm/client.py`, `llm/breakers.py`, `llm/cost.py`, `llm/prompts.py`, `generation/cache.py` |
| `10_generation_pipeline.md` | Implementing `generation/pipeline.py`, the background task, SSE stream, default-theme fixture path |
| `11_game_engine.md` | Implementing anything in `engine/` — dice, turns, AI round, chapters, persistence, win condition |
| `12_rest_api.md` | Implementing any route, middleware, exception handler, or the FastAPI `main.py` wiring |

---

## frontend/ — All frontend in one file (manageable size)

| File | Read when... |
|------|-------------|
| `13_frontend.md` | Implementing any React component, Zustand store, API client, screen, hook, or design token |

> **Tip:** §13.1–13.6 = stores + API layer. §13.7–13.12 = components + screens.
> Load this file, then work on the relevant sections only.

---

## operations/ — Before shipping or writing tests

| File | Read when... |
|------|-------------|
| `14_deployment_and_ops.md` | Writing Dockerfiles, docker-compose, Caddyfile, GitHub Actions CI, or any deployment recipe |
| `15_acceptance_and_tests.md` | Writing any test file, the acceptance criteria, manual QA checklist, or deciding "is this done?" |

---

## reference/ — Consult as needed, not sequentially

| File | Read when... |
|------|-------------|
| `16_v2_roadmap.md` | You want to understand what comes after v1, or you find a `# TODO(v2)` comment in the code |
| `17_prompt_templates.md` | Creating or editing any `.j2` file in `backend/prompts/` |

---

## Cross-reference cheat sheet

| If you're implementing... | Read this |
|---------------------------|-----------|
| `schemas/*.py` | `data/06_data_models.md` |
| `models/*.py` | `data/07_database_schema.md` |
| `migrations/` | `data/07_database_schema.md` §7.7–7.8 |
| `llm/client.py` | `backend/09_llm_integration.md` |
| `generation/pipeline.py` | `backend/10_generation_pipeline.md` |
| `generation/cache.py` | `backend/09_llm_integration.md` §9.10 |
| `engine/*.py` | `backend/11_game_engine.md` |
| `auth/*.py` | `backend/08_auth_and_sessions.md` |
| `routes/*.py` | `backend/12_rest_api.md` |
| `middleware/*.py` | `backend/12_rest_api.md` §12.6–12.9 |
| `prompts/*.j2` | `reference/17_prompt_templates.md` |
| `store/*.ts` | `frontend/13_frontend.md` §13.3–13.5 |
| `api/*.ts` | `frontend/13_frontend.md` §13.6 |
| `components/*.tsx` | `frontend/13_frontend.md` §13.8 |
| `screens/*.tsx` | `frontend/13_frontend.md` §13.7 |
| `types/api.ts` | `frontend/13_frontend.md` §13.10 |
| `styles/tokens.css` | `frontend/13_frontend.md` §13.9 |
| `Dockerfile` | `operations/14_deployment_and_ops.md` §14.3–14.4 |
| `docker-compose.yml` | `operations/14_deployment_and_ops.md` §14.5 |
| `Caddyfile` | `operations/14_deployment_and_ops.md` §14.6 |
| `tests/*.py` | `operations/15_acceptance_and_tests.md` §15.3 |
| `src/__tests__/*.tsx` | `operations/15_acceptance_and_tests.md` §15.4 |
