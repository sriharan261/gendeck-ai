# 04. System Architecture

> [!note] **Section 4 of 17** · [↑ Index](00_README.md) · [← 03. Tech Stack & Dependency Rationale](03_tech_stack.md) · [05. Project Layout →](05_project_layout.md)

---

## 4.1 Architectural summary

DeckGen RPG v1 is a **two-process web application**: a FastAPI backend and a React SPA, deployed as **separate origins** and communicating over HTTPS + CORS with credentialed cookies. The backend is a single Python monolith — no worker processes, no message queues, no microservices. It talks to **Postgres** for durable state (users, sessions, games, turns, decks) and **Redis** for ephemeral state (rate limits, cache, stream buffers, session-id → user-id lookup).

Every LLM call routes through one module (`llm_client.py`) that uses **LiteLLM + Instructor** for provider-agnostic calls with typed Pydantic outputs. The LLM is a runtime dependency for two operations only: deck generation at game start, and per-turn narrative generation. Everything else is deterministic Python.

The shape is intentionally boring. Every component is a well-understood piece of tech a solo developer can operate without a platform team. v2 (multiplayer + analytics) slots in at named seams called out throughout this section — no foundational rewrites required.

## 4.2 Component diagram

```mermaid
graph TB
    subgraph Browser["Browser (React SPA)"]
        UI[React UI + Zustand store]
    end

    subgraph Backend["FastAPI backend (single process)"]
        CORS[CORS + cookie middleware]
        AUTH[Auth module]
        RL[Rate limiter middleware]
        API[REST route handlers]
        ENG[Game engine]
        GEN[Card generation pipeline]
        LLM[llm_client.py<br/>LiteLLM + Instructor]
    end

    subgraph Stores["Stateful services"]
        PG[(Postgres<br/>users, games, turns, decks)]
        RD[(Redis<br/>sessions, cache, rate limits)]
    end

    subgraph External["External services"]
        PROV[LLM provider<br/>OpenAI / Anthropic / etc.]
        MAIL[Resend<br/>magic link email]
    end

    UI -->|HTTPS + credentialed cookies| CORS
    CORS --> AUTH
    AUTH --> RL
    RL --> API
    API --> ENG
    API --> GEN
    GEN --> LLM
    ENG --> LLM
    AUTH --> RD
    RL --> RD
    GEN --> RD
    ENG --> PG
    AUTH --> PG
    GEN --> PG
    LLM --> PROV
    AUTH --> MAIL
```

**Reading the diagram:** every incoming request flows top-to-bottom through CORS → Auth → Rate Limiter → Route handler. The route handler delegates to either the game engine or the generation pipeline. Only two components talk to the LLM provider (`llm_client.py`). Only the auth module talks to the email provider. Postgres is the source of truth for anything that needs to survive a restart; Redis holds everything that can be recomputed.

## 4.3 Component responsibility table

| Component | Owns | Does NOT own |
|---|---|---|
| **React UI + Zustand store** | All client-side UI state (current screen, selected prompt, cards rendered so far), rendering, user input capture | Game rules, card content, authentication truth |
| **CORS + cookie middleware** | Enforcing allowed origins, attaching `SameSite=None; Secure; HttpOnly` cookies | Identifying the user |
| **Auth module** | Magic-link issuance + verification, session creation, guest-session upgrade, session-to-user lookup | Application logic, rate limiting |
| **Rate limiter middleware** | Per-user and global budgets for LLM-backed endpoints, 429 responses, circuit breaker when global budget trips | Auth decisions, business logic |
| **REST route handlers** | HTTP-layer concerns (parsing, validation, status codes, response shaping) | Game rules, persistence details |
| **Game engine** | Turn logic, win condition, dice rolls, outcome selection, SP accounting, game-state transitions | LLM calls other than per-turn narrative, HTTP, auth |
| **Card generation pipeline** | Theme normalization, deck-generation orchestration, companion generation, schema validation, cache read/write, streaming assembly | Playing the game, persistence of finished games |
| **llm_client.py** | All LLM calls, provider routing, retries on schema failure, timeout enforcement, cost logging, streaming iterator | Prompts themselves (those live in `prompts/`) |
| **Postgres** | Users, sessions (optional shadow), games, turns, generated decks (as JSONB), magic-link tokens | Rate-limit counters, stream buffers |
| **Redis** | Session-id → user-id map, prompt-hash → deck cache, rate-limit counters, per-game streaming buffers, circuit-breaker flags | Anything that must survive a restart |

## 4.4 Request lifecycle — "User generates a deck and starts a game"

The most complex flow in v1. Happens once per game.

1. User is on the prompt screen, types *"A derelict starship orbiting a dying sun"*, submits.
2. React calls `POST /api/games` with `{prompt, optional structured fields}` and the session cookie.
3. **CORS middleware** verifies origin against allowlist; passes.
4. **Auth middleware** reads the session cookie, looks up session-id in Redis → `user_id` (or `guest_id`). Attaches to request context. If missing, issues a fresh guest session automatically.
5. **Rate limiter** checks: has this user generated a deck in the last N seconds? Has the global daily LLM budget tripped? If either fails, return 429 with retry-after.
6. **Route handler** validates the payload against `CreateGameRequest` Pydantic model, computes `prompt_hash = sha256(normalized_prompt)`.
7. Route handler asks the **generation pipeline** for a deck:
   a. Check Redis `deck_cache:{prompt_hash}` — hit? return cached deck, skip to step 9.
   b. Miss? Allocate a stream buffer in Redis (`stream:{game_id}`), return immediately to the route handler with a `game_id` and start generation in a background task.
8. Route handler returns `202 Accepted` with `{game_id, stream_url: "/api/games/{id}/deck-stream"}`. React navigates to the loading screen and opens an SSE connection to the stream URL.
9. Background task calls `llm_client.generate_deck(prompt, theme)`:
    - LiteLLM routes to the configured provider.
    - Instructor enforces the `GeneratedDeck` Pydantic schema.
    - Each card, as it's generated (via streaming structured output), is pushed to the Redis stream buffer and a companion generation call is kicked off in parallel.
10. SSE endpoint reads from the Redis stream buffer and pushes each card to the client as it arrives. React renders cards into the UI as they stream.
11. When generation completes: the full deck is written to Postgres (`games.deck` as JSONB), the Redis cache is populated, the stream buffer is closed with a terminal message, and the game is marked `status='ready'`.
12. React sees the terminal message, transitions to the game screen, ready for turn 1.

**Failure paths** (expanded in §4.10): LLM returns invalid schema → Instructor retries up to 2 times → on third failure, the game is marked `status='failed'`, the stream closes with an error, the client shows an error screen with a "try a different prompt" CTA. No silent fallback, no static deck substitution.

## 4.5 Request lifecycle — "User takes a turn"

Happens many times per game. Fast path.

1. User clicks **Roll the Die** in the React UI.
2. `POST /api/games/{id}/roll-dice` with session cookie.
3. CORS → Auth → Rate limiter (roll-dice has a trivial limit, not an LLM one).
4. Route handler loads `GameState` from Postgres, verifies the current player is the requesting user, verifies the phase is `roll`.
5. Engine rolls d6 server-side, stores the pending result in the game row, advances phase to `card`, returns the `DiceRoll` object.
6. UI animates the die, then enables **Commit to Story**.
7. User clicks Commit. `POST /api/games/{id}/end-turn`.
8. Engine pops top card from the in-game deck, selects outcome matching the dice result type, adds SP to the player.
9. Engine calls `llm_client.generate_turn_narrative(...)` — single LLM call, **rate-limited**.
10. Engine simulates the three AI companions' turns deterministically (no LLM calls for AI turns — uses pre-written `consequence` strings from the generated deck, matching base-game behavior). One LLM call per AI companion generates a one-line reaction dialogue.
11. Full updated game state (including `turn_events[]` for human and all AI companions) is persisted to Postgres in a single transaction.
12. Response returned. React renders the narrative, then the player hits **Next** to reveal each AI companion's turn.
13. If any player hit 50 SP, engine calls `generate_victory_narrative`, marks game `status='ended'`, returns the victory screen payload.

**v2 seam — multiplayer:** steps 5 and 11 are where turn broadcast will attach. In v1, the response is returned to the acting player only. In v2, the same state-update transaction will publish to a Redis channel, and a WebSocket layer (new, attached at the route-handler level) will fan out to other seated humans.

## 4.6 Request lifecycle — "Returning user resumes a game"

Covers the session-cookie path and game-state hydration.

1. User returns to the site. React app mounts, hits `GET /api/me`.
2. Session cookie present → auth middleware resolves `user_id` → route handler returns `{user_id, email, active_games: [...]}`.
3. React shows an "Continue your adventure" CTA if `active_games` is non-empty.
4. User clicks a game → React calls `GET /api/games/{id}`.
5. Handler checks ownership (`game.owner_user_id == request.user_id`), loads full `GameState` from Postgres (single query, since everything including the deck is in one row as JSONB).
6. Response contains the complete game state including full narrative log. React rehydrates the game screen exactly where the user left off.

**Session cookie missing or expired:** auth middleware creates a fresh guest session automatically. User lands on a clean landing page with no active games.

**Session cookie for an account but token invalid (rotated, revoked):** 401 returned; React redirects to login.

## 4.7 Data flow summary

| Edge | Payload | Protocol |
|---|---|---|
| Browser → Backend | JSON over HTTPS, credentialed cookie | REST |
| Backend → Browser (deck generation) | Server-Sent Events, one card per frame | SSE over HTTPS |
| Backend → Postgres | SQL via SQLAlchemy (async) | TCP |
| Backend → Redis | RESP via `redis.asyncio` | TCP |
| Backend → LLM provider | HTTPS, LiteLLM handles provider-specific format | HTTPS |
| Backend → Resend | HTTPS JSON | HTTPS |

## 4.8 Concurrency model

FastAPI runs with **Uvicorn, async workers only**. All I/O — Postgres, Redis, LLM calls, email — goes through async clients (`asyncpg` via SQLAlchemy async, `redis.asyncio`, `httpx` under LiteLLM). The only CPU-heavy work is Pydantic validation, which is fast enough to not need offloading.

**Deck generation runs as a FastAPI `BackgroundTask`** attached to the initial request. It's not a separate worker process. This keeps v1 to a single deployable unit. If deck generation throughput ever becomes a problem (it won't in single-player v1), the obvious fix is to add an RQ or Arq worker — but that's v2+ territory.

**Per-turn narrative LLM calls block the request** — typical latency is 2–4 seconds, acceptable for the turn-commit UX which already feels like a moment of suspense.

**v2 seam — analytics:** when analytics lands, the async request context is where structured events will be emitted. Keeping everything async means emitting an event never blocks user-facing work.

## 4.9 State management philosophy

**One authoritative source per piece of data.** This is the rule that keeps the system debuggable.

| Data | Authoritative store | Why |
|---|---|---|
| User accounts, email → user_id | Postgres (`users` table) | Durable, source of truth |
| Active session → user_id | Redis (`session:{sid}` key) | Fast lookups on every request; Postgres shadow (optional) for audit only |
| Live game state | Postgres (`games.state_json` JSONB) | Must survive restarts, resumable |
| Turn history | Postgres (`turns` table) | Durable, queryable for replay |
| Generated decks | Postgres (`games.deck` JSONB), plus Redis cache keyed by prompt hash | Postgres for the game that used it, Redis for fast reuse |
| Rate-limit counters | Redis (atomic INCR with EXPIRE) | Ephemeral, high-frequency, Postgres is wrong tool |
| In-flight streaming cards | Redis (list or stream) | Short-lived, Postgres would be overkill |
| Client UI state | Zustand in React | Scoped to the browser tab, not durable |

**Rule of thumb:** if losing it on a Redis restart would be catastrophic, it lives in Postgres. If recomputing or re-fetching it is acceptable, Redis is fine.

## 4.10 Rate limiting architecture

Rate limiting is a **first-class architectural concern** because LLM calls are the largest cost and the largest failure mode. The limiter sits in the middleware chain between auth and the route handlers.

**Three layers:**

1. **Per-user budget** — applied to LLM-backed endpoints only (`POST /api/games`, `POST /api/games/{id}/end-turn` when it triggers narrative generation). Default: 10 deck generations per user per 24h, 500 narrative generations per user per 24h. Enforced via Redis `INCR` + `EXPIRE` on keys like `rl:user:{user_id}:deck:{date}`. Guest sessions share a single pooled bucket across all guests (to prevent infinite guest-session cycling from bypassing limits).

2. **Global daily LLM budget** — a circuit breaker. When cumulative estimated LLM spend for the day crosses a configurable threshold (env var `DAILY_LLM_BUDGET_USD`, default $10 for v1), a flag `breaker:llm:open` is set in Redis with a TTL until midnight UTC. All LLM endpoints return 503 with a clear message until the breaker resets. Cost estimates come from LiteLLM's per-call cost accounting, accumulated in `counter:llm:spend:{date}`.

3. **Retry-storm protection** — when the LLM provider returns 5xx or timeouts, `llm_client.py` retries with exponential backoff (handled by LiteLLM's built-in retry logic). But if ≥3 consecutive LLM calls fail across any users, the circuit breaker `breaker:llm:unhealthy` opens for 60 seconds. This prevents a failing provider from being hammered into a larger bill.

**Behavior on limit hit:**
- Per-user exceeded → `429 Too Many Requests` with `Retry-After` header showing seconds until reset.
- Global budget tripped → `503 Service Unavailable` with message "Daily LLM budget reached. Games already in progress are unaffected." Turn-narrative endpoints specifically still work for games already in progress (their deck is already generated, turn narratives are a smaller cost, and killing mid-game is worse UX than letting them finish).
- Provider unhealthy breaker → `503` with a retry-after of 60s.

**v2 seam — multiplayer:** rate limits will need a per-match component as well (one match shouldn't be able to drain the global budget). The per-user layer extends naturally.

## 4.11 LLM failure boundary

Every LLM call in the system — deck generation, companion generation, turn narrative, victory narrative — flows through `llm_client.py` and obeys the same failure policy:

1. **Timeout:** each call has a hard timeout (deck: 45s, companion: 20s, narrative: 15s). Exceeded → counted as a failure.
2. **Retry:** on failure, Instructor retries up to 2 more times (total of 3 attempts) with exponential backoff. Schema-validation failures are retried with the validation error fed back to the model as corrective context.
3. **Hard failure:** all retries exhausted → the calling code gets an exception (`LLMGenerationError`). No fallbacks, no static deck substitution.
4. **User-facing behavior:**
   - Deck generation fails → game is marked `status='failed'`, SSE stream closes with error, client shows an error screen: *"The narrative engine couldn't weave your tale. Try a different prompt."* The game record is kept (useful for debugging prompts that reliably fail).
   - Turn narrative fails → turn is rolled back, SP not awarded, user sees a retry button that re-issues the turn. Game state remains coherent.
5. **Circuit breaker:** covered in §4.10.

## 4.12 Security boundaries

Spelled out more thoroughly in §8 (Auth), but the architectural posture is:

- **Trusted:** the backend process, Postgres, Redis (all inside the deployment boundary).
- **Untrusted:** the browser, user input, LLM provider output.
- **Validation:** every input at the HTTP boundary is Pydantic-validated. Every LLM output is Pydantic-validated via Instructor. No untyped dicts flow into the game engine.
- **CSRF:** session cookies are `SameSite=Lax` for same-site requests and `SameSite=None; Secure` across origins. Mutating endpoints additionally require a CSRF token submitted in a custom header (which cross-origin attackers can't read due to CORS preflight).
- **CORS:** allowlist is env-configured (`ALLOWED_ORIGINS` env var). `allow_credentials=true` is required for cookie auth to work.
- **Secrets:** no API keys in the frontend, ever. LLM keys are env vars on the backend only.
- **Prompt-injection awareness:** user prompts go into LLM calls. The LLM's outputs are treated as content, not instructions — they're parsed into the `GeneratedDeck` schema and never evaluated as code. We don't execute anything the LLM returns.

## 4.13 Observability seams

v1 is minimal but structured so v2 analytics plugs in cleanly:

- **Structured logging:** every log line is JSON with fields `{timestamp, level, request_id, user_id, route, event, ...context}`. Using `structlog` or stdlib logging with a JSON formatter.
- **Request IDs:** generated by a middleware early in the chain, propagated through all downstream calls (including LLM client). Returned in `X-Request-Id` response header so the user can report it.
- **Metrics emitted:** LLM call duration + cost + provider, deck generation total time, cache hit rate, turn latency, rate-limit rejections, circuit-breaker openings. v1 writes these as structured log events. v2 can pipe them into Prometheus/Grafana or a hosted provider by adding one exporter — the emission points don't change.
- **v2 seam — analytics:** the structured log events are effectively the analytics event stream already. v2 will formalize a subset of them into a typed event schema (`DeckGenerated`, `GameStarted`, `TurnTaken`, `GameCompleted`, `PromptSubmitted`) and route to a warehouse. v1 code that emits these events doesn't change — only the sink does.

## 4.14 v2 extension points (consolidated)

Threaded into the sections above, but summarized here for the solo dev building v1:

| v2 concern | Attaches at | v1 preparation |
|---|---|---|
| Multiplayer (4 humans) | Game engine turn-commit + new WebSocket module at route-handler layer | Game state is already in Postgres, already transactional. `match_participants` table (§7) instead of `game.owner_user_id` only |
| Real-time turn broadcast | Redis pub/sub after turn-commit transaction | Redis is already in the stack. Turn-commit is already a single transaction — just publish after commit. |
| Per-match rate limits | Rate limiter middleware | Middleware already exists, extending to a third bucket is trivial |
| Analytics event pipeline | Structured logging sink | Emission points already in code; v2 adds a typed subset + a sink |
| Admin tooling | New FastAPI routes behind an `is_admin` check | `users.is_admin` column added in v1 schema (§7) for zero migration cost later |

## 4.15 Anti-patterns to avoid

Explicit list so Claude Code doesn't "helpfully" do these while building:

1. **Do not put live game state in an in-memory Python dict.** The base game does this (`PENDING_DICE[game_id]`). We're replacing it with Postgres-backed state. Never reintroduce it.
2. **Do not add a second LLM abstraction.** All LLM calls go through `llm_client.py`. No direct `openai.ChatCompletion.create(...)` anywhere, no LangChain, no OpenRouter SDK, no bare `httpx` to provider URLs.
3. **Do not add a separate worker process** (Celery, RQ, Arq) in v1. FastAPI `BackgroundTask` is sufficient for deck generation. If throughput ever becomes an issue, that's a v2 decision.
4. **Do not put LLM API keys in the frontend.** Ever, under any circumstance. All LLM traffic is backend-only.
5. **Do not add WebSockets** in v1. Deck generation uses SSE (one-way streaming, simpler). WebSockets come with v2 multiplayer.
6. **Do not use an ORM feature that isn't SQLAlchemy core or Alembic.** No auto-magic session middleware, no third-party "simpler" ORMs. Boring, documented tools only.
7. **Do not add a client-side router that rewrites the URL without consulting the backend.** React Router is fine; "single big screen with conditional components" is also fine. Don't invent anything exotic.
8. **Do not skip the rate limiter "temporarily for dev."** Keep it on in dev with high limits; never gate it behind an env flag that could leak to prod as off.


