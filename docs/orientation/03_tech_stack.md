# 03. Tech Stack & Dependency Rationale

> [!note] **Section 3 of 17** · [↑ Index](00_README.md) · [← 02. Non-Goals](02_non_goals.md) · [04. System Architecture →](04_architecture.md)

---

## 3.1 Stack summary

| Layer | Choice | Version |
|---|---|---|
| **Backend runtime** | Python | 3.12 |
| **Backend framework** | FastAPI | latest |
| **ASGI server** | Uvicorn | latest |
| **Python package manager** | uv | 0.5+ |
| **ORM** | SQLAlchemy async (core + ORM) | 2.x |
| **Migrations** | Alembic | latest |
| **PG driver** | asyncpg (via SQLAlchemy) | latest |
| **Validation** | Pydantic | v2 |
| **LLM routing** | LiteLLM + Instructor | latest |
| **Email provider** | Resend | — |
| **Error tracking** | Sentry | — |
| **Logging** | structlog | latest |
| **Prompt templates** | Jinja2 | latest |
| **Database** | PostgreSQL | 16 |
| **Cache / sessions / streams** | Redis | 7 |
| **Frontend framework** | React | 18 |
| **Frontend build** | Vite | 5 |
| **Frontend language** | TypeScript (strict) | 5 |
| **Frontend package manager** | pnpm | 9 |
| **State management** | Zustand | latest |
| **Styling** | CSS Modules + CSS custom properties | — |
| **Component library** | Hand-rolled | — |
| **Testing — backend** | pytest + testcontainers | latest |
| **Testing — frontend** | Vitest + React Testing Library + MSW | latest |
| **Accessibility testing** | vitest-axe | latest |
| **Container orchestration (dev)** | docker-compose | v2 |
| **Edge / TLS (self-host)** | Caddy | 2 |
| **CI** | GitHub Actions | — |

## 3.2 Rationale by choice

**Python 3.12.** 3.12 is modern enough for built-in `TypedDict`/`Generic` ergonomics and stable `asyncio` semantics without being bleeding edge. 3.13 adds the free-threaded PEP 703 path which is interesting but not yet production-hardened for the libraries we depend on.

**FastAPI.** Async-native, Pydantic-integrated, OpenAPI out of the box, minimal ceremony. The alternatives — Litestar, Quart, Starlette directly — don't materially differentiate at v1 scope and have smaller ecosystems. Flask with asyncio support is a retrofit, not a fit.

**Uvicorn.** FastAPI's canonical server. Hypercorn is viable but less defaulted. Gunicorn + Uvicorn workers is a production pattern we don't need at v1 scale; single Uvicorn process with async workers handles expected load.

**uv.** Astral's Python package manager. Fast (10–100x pip for cold installs), lockfile-driven (`uv.lock`), single-binary install, same CLI surface as pip-tools. The alternatives — Poetry, Pipenv, Hatch — are all fine; uv is the new standard and its speed noticeably improves dev and CI cycle time. Ecosystem compatibility is complete (uses standard pip wheels).

**SQLAlchemy 2.x async.** The only Python ORM that does async properly while also letting you drop to raw SQL when needed. SQLModel is a thin wrapper; Tortoise ORM's schema migration story is weaker than Alembic's. For a single-developer project with one database, the ORM-or-core flexibility matters.

**Alembic.** Native companion to SQLAlchemy; autogeneration works; async migrations work (§7.7). Yoyo-migrations and hand-rolled SQL files are simpler but less featured.

**asyncpg.** Fastest Postgres driver for Python async; used via SQLAlchemy's async engine. No direct asyncpg code in the app.

**Pydantic v2.** The de facto Python validation library. v2 is a complete rewrite with significant speed and ergonomics gains over v1. Every boundary in the app is Pydantic-validated (§6.1).

**LiteLLM + Instructor.** LiteLLM abstracts provider APIs into a single OpenAI-compatible call surface (§9.3) — the portability primitive. Instructor layers typed-output-with-retry on top — the reliability primitive. Together they give typed, provider-agnostic LLM calls in ~5 lines per call site. Alternatives: LangChain (too much framework), raw provider SDKs (loses portability), OpenRouter (adds a hosted dependency). The §9 rationale describes the v2 migration path if LiteLLM ever ceases to be the right choice.

**Resend for email.** Magic-link email only, no marketing email, no templates beyond plain-text + minimal HTML. Resend's free tier (3000/month) is more than v1 will use; the API is minimal. Alternatives: SendGrid (heavier, enterprise-oriented), Mailgun (fine, similar), AWS SES (cheapest but higher setup cost).

**Sentry.** Dominant error-tracking tool; free tier (5K events/mo) covers v1; SDK for both Python and React; PII scrubbing configurable. Rollbar / Bugsnag are equivalents; Sentry is picked for ecosystem depth. Env-var-gated so local dev is clean.

**structlog.** Structured JSON logs with context propagation via `contextvars`. Works well with async. Alternative: Python's stdlib logging with a JSON formatter — functional, but structlog's context binding and processor pipeline are significantly more ergonomic.

**Jinja2 for prompts.** Prompts are text templates with variable substitution; Jinja2 is overkill for f-strings but underkill's dev-iteration workflow (hot-reload, `StrictUndefined`, `{%- if %}` conditionals for optional fields). Alternative: f-strings + string concatenation, which falls apart as prompts grow.

**PostgreSQL 16.** Widely supported by every managed platform, stable, SQL standard, JSONB is a first-class citizen, partial indexes and CHECK constraints are mature. 17 is too recent for broad managed-provider support; 15 and earlier lack minor features we use. Postgres vs. MySQL / SQLite / MongoDB: the relational model fits the data (§7.1).

**Redis 7.** Pub/sub for v2 multiplayer, streams for v1 SSE, sorted sets for rate limiting, key/value for sessions and cache. Every major managed platform has Redis. Valkey (the fork) is a drop-in replacement; either works. Alternatives: Memcached (simpler, but no streams, no pub/sub, no sorted sets), KeyDB (fork, less ecosystem).

**React 18.** The boring default for browser UIs. Alternatives: Svelte (excellent DX, smaller ecosystem for hiring), SolidJS (great but very small), Vue (bigger break from React conventions). React wins on familiarity and the fact that Claude Code generates it extremely well.

**Vite.** Modern frontend build tool; fast HMR, small output, ESM-native. Alternatives: Next.js (SSR we don't need), Create React App (deprecated), Parcel (less mature). Vite is the clear v1 default.

**TypeScript strict.** No `any`, `strictNullChecks`, `noImplicitReturns`. Caught bugs before they ship. The ~5% extra typing annotation overhead pays back within the first week of iteration.

**pnpm.** Fast, disk-efficient (shared store across projects), deterministic (`pnpm-lock.yaml` equivalent to npm's lockfile but more strict). Alternatives: npm (slower, fine), yarn (fine, no material advantage over pnpm for our scale), bun (too new for production confidence).

**Zustand.** Minimal global-state library, ~1kb gzipped, hooks-native, no boilerplate. Alternatives: Redux Toolkit (overkill for v1), Jotai (atom-based, different mental model), MobX (observable-based). Zustand matches the app's shape: ~3 stores, ~15 total actions.

**CSS Modules + CSS custom properties.** Scoped CSS without the runtime cost of CSS-in-JS, supported natively by Vite. Design tokens as CSS variables (§13.9) keep visual consistency cheap. Alternatives: Tailwind (utility approach, AI-generated aesthetic risk), Emotion/styled-components (runtime overhead, build complexity). For 8 components and a small design vocabulary, CSS Modules is the right fit.

**Hand-rolled components.** 8 components (§13.8), all ~30–80 lines each. A component library adds a dep, bundles weight, imposes aesthetic conventions. Justified for apps with many modals, dropdowns, dialogs; not justified for v1's screen shapes.

**pytest + testcontainers.** pytest is the Python testing default; testcontainers spins up real Postgres / Redis in tests without mocking (§5.10). Alternatives: unittest (less ergonomic), and mocked-DB approaches that drift from production behavior.

**Vitest + RTL + MSW.** Vitest is Vite-native, fast. React Testing Library is the component-testing standard. MSW mocks the API layer at the network level, reusing the same fetch path as production code. Alternatives: Jest (slower, not Vite-native), enzyme (deprecated), nock (less ergonomic than MSW).

**vitest-axe.** `axe-core` integrated into Vitest for automated accessibility assertions (§15.4). Catches regressions cheaply. Alternative: manual QA only (loses regression safety).

**docker-compose.** Boring, battle-tested local-dev container orchestration. Alternatives for local: Tilt, Skaffold (Kubernetes-centric), Docker Swarm (abandoned). docker-compose is the right answer for a solo dev.

**Caddy 2.** Self-hosted TLS terminator with automatic Let's Encrypt, HTTP→HTTPS redirect, reverse proxy, one-file config (§14.6). Alternatives: nginx (more config ceremony, no auto-TLS out of box), Traefik (fine, more features you don't need), HAProxy (heavier).

**GitHub Actions.** Ubiquitous, free for open-source, sufficient matrix testing for v1. Alternatives: GitLab CI (great but requires GitLab), CircleCI (fine, separate vendor). GitHub Actions is the lowest-friction choice if the repo is on GitHub.

## 3.3 What's NOT in the stack (and why)

Short honest list of things people reach for reflexively that v1 doesn't use.

- **LangChain / LlamaIndex** — too much framework for the 4-call LLM surface; §9 rationale covers this fully.
- **GraphQL** — 11 endpoints, simple shapes. REST is the right answer.
- **Kubernetes** — orchestration overkill for 2 containers. Add when and if horizontal scale genuinely matters.
- **Celery / RQ / Arq** — background-task complexity not needed when FastAPI `BackgroundTask` works (§4.8).
- **Passport.js, Authlib, python-social-auth** — v1 auth is magic-link only; ~200 lines of hand-written code.
- **Storybook** — 8 components don't benefit from a browser harness.
- **Playwright / Cypress** — deferred to v2 (§16.6); v1 uses manual QA checklist.
- **Prometheus / Grafana** — structured logs + Sentry cover v1 observability; add metrics in v2.
- **Redis Sentinel / Redis Cluster** — single Redis instance handles v1 load; HA is v2+.
- **Postgres read replicas** — same reasoning.
- **Content delivery networks for the frontend** — nginx-served SPA is fine at v1 scale.
- **OpenTelemetry** — considered; the `request_id` propagation in §12.9 gives us 80% of trace-equivalent debuggability at 1% of the integration cost.

If any of these appear during v1 implementation, treat it as a scope-creep alarm. Stop and justify.


