# 12. REST API

> [!note] **Section 12 of 17** · [↑ Index](00_README.md) · [← 11. Game Engine](11_game_engine.md) · [13. Frontend →](13_frontend.md)

---

## 12.1 Philosophy

Route handlers are thin. Every endpoint does exactly three things: parse the request through a Pydantic schema, call one engine or pipeline function, shape the response through a Pydantic schema. Business logic lives in `engine/*` and `generation/*`; HTTP logic lives in `routes/*`. The two never mingle.

Error bodies have one shape (`ErrorResponse` from §6.7). Auth is one dependency. CSRF is one dependency. Rate limiting is one dependency applied selectively. When a solo dev adds a new endpoint, they pick from a small menu of building blocks, never invent HTTP-layer primitives.

All routes live under `/api/*` (no version prefix — v1 ships unprefixed; versioned prefixes arrive only when v2 requires breaking changes). JSON only, everywhere.

## 12.2 Endpoint catalog

Every v1 endpoint at a glance.

| Method | Path | Auth | Rate limit | CSRF | Purpose |
|---|---|---|---|---|---|
| `GET` | `/health` | none | — | — | Liveness probe (process alive) |
| `GET` | `/ready` | none | — | — | Readiness probe (DB + Redis reachable) |
| `POST` | `/api/auth/login` | none | login | — | Request magic-link email |
| `POST` | `/api/auth/verify` | none | verify | — | Consume magic-link token, issue session |
| `POST` | `/api/auth/logout` | any | — | ✓ | Drop current session |
| `GET` | `/api/me` | any (guest-or-auth) | — | — | Current user + active games |
| `POST` | `/api/games` | any (guest-or-auth) | deck-gen | ✓ | Create a new game; starts generation |
| `GET` | `/api/games/{game_id}` | any (must own) | — | — | Load full game state (resume) |
| `GET` | `/api/games/{game_id}/deck-stream` | any (must own) | — | — | SSE: stream cards during generation |
| `POST` | `/api/games/{game_id}/roll-dice` | any (must own) | — | ✓ | Roll d6 for current turn |
| `POST` | `/api/games/{game_id}/end-turn` | any (must own) | narrative | ✓ | Commit turn + run AI round |

**Row-count sanity:** 11 endpoints. That's the entire v1 API surface. If a solo dev is about to add a 12th, they should stop and ask whether it belongs in an existing handler first.

## 12.3 Route file layout

```
backend/src/deckgen/routes/
├── __init__.py
├── auth.py       # /api/auth/* + /api/me
├── games.py      # /api/games + /api/games/{id} + roll-dice + end-turn
├── stream.py     # /api/games/{id}/deck-stream  (isolated for SSE specifics)
└── health.py     # /health + /ready
```

**Router mounting order** in `main.py` — order matters only for route-pattern overlaps, which we don't have; listed alphabetically for stability:

```python
# main.py (excerpt)
app.include_router(auth.router)
app.include_router(games.router)
app.include_router(health.router)
app.include_router(stream.router)
```

Each file declares one `router = APIRouter()` with no prefix — full paths are spelled out on each handler, so grepping for a URL finds it instantly. The consistency is worth the minor duplication over prefix-chaining.

## 12.4 Per-endpoint specifications

### 12.4.1 `GET /health`

```python
# routes/health.py
@router.get("/health", status_code=200)
async def health() -> dict[str, str]:
    return {"status": "ok"}
```

Always 200 if the Python process is alive. No DB or Redis check. Used as the Docker container's liveness probe.

### 12.4.2 `GET /ready`

```python
@router.get("/ready")
async def ready(
    db: Annotated[AsyncSession, Depends(get_async_session)],
) -> dict[str, str] | JSONResponse:
    try:
        await db.execute(text("SELECT 1"))
        await redis.ping()
        return {"status": "ready"}
    except Exception as e:
        return JSONResponse(status_code=503, content={
            "status": "not_ready", "reason": str(e),
        })
```

Returns `503` if either dependency is unreachable. Used as the Docker container's readiness probe — orchestrator won't route traffic to an unready container.

### 12.4.3 `POST /api/auth/login`

**Auth:** none. **Rate limit:** `login` bucket (5/email/hour, 20/IP/day). **CSRF:** not required (unauthenticated).

```python
# routes/auth.py
@router.post("/api/auth/login", status_code=202)
async def login(
    req: LoginRequest,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_async_session)],
    _rl: Annotated[None, Depends(require_login_rate_limit)],
) -> Response:
    await magic_link.issue(
        db, email=req.email,
        ip=request.client.host, user_agent=request.headers.get("user-agent", ""),
    )
    # Constant response time floor; see §8.3 step 8
    await _pad_response_time(start=request.state.start_time, floor_ms=200)
    return Response(status_code=202)
```

**Responses:**
- `202 Accepted` — magic link sent (or silently not, if user doesn't exist or send failed). Empty body.
- `429 Too Many Requests` — rate limited. `ErrorResponse` body with `retry_after`.
- `422 Unprocessable Entity` — email malformed. FastAPI-default validation body, translated to `ErrorResponse` by exception handler.

### 12.4.4 `POST /api/auth/verify`

**Auth:** none. **Rate limit:** `verify` bucket (10/token/hour, 50/IP/hour). **CSRF:** not required.

```python
@router.post("/api/auth/verify")
async def verify(
    req: VerifyRequest,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_async_session)],
    _rl: Annotated[None, Depends(require_verify_rate_limit)],
) -> MeResponse:
    user = await magic_link.verify(db, token=req.token)
    # Merge guest session if present (see §8.9)
    existing = request.state.session
    if existing is not None and existing.kind == "guest" and existing.user_id != user.id:
        user = await magic_link.merge_guest_into(db, guest_user_id=existing.user_id, target_user=user)
    sid = await session_store.issue(user_id=user.id, kind="authenticated")
    _set_session_cookie(response, sid=sid, ttl_days=30)
    return await _build_me_response(db, user)
```

**Responses:**
- `200 OK` — valid token. Body = `MeResponse`. `Set-Cookie: deckgen_session=...`.
- `400 Bad Request` — invalid, expired, or already-used token. `ErrorResponse { error_code: "invalid_token" }` (no distinction, prevents info leak).
- `429 Too Many Requests` — rate limited.

### 12.4.5 `POST /api/auth/logout`

**Auth:** any session (including guest). **Rate limit:** none. **CSRF:** required.

```python
@router.post("/api/auth/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    _csrf: Annotated[None, Depends(require_client_header)],
) -> Response:
    session = request.state.session
    if session is not None:
        await session_store.delete(session.sid)
    _clear_session_cookie(response)
    return Response(status_code=204)
```

**Responses:**
- `204 No Content` — always (idempotent). `Set-Cookie: deckgen_session=; Max-Age=0`.
- `400 Bad Request` — missing CSRF header. `ErrorResponse { error_code: "csrf_required" }`.

### 12.4.6 `GET /api/me`

**Auth:** guest-or-auth (guest auto-issued by middleware). **Rate limit:** none. **CSRF:** not required (GET).

```python
@router.get("/api/me")
async def me(
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_async_session)],
) -> MeResponse:
    return await _build_me_response(db, user)


async def _build_me_response(db: AsyncSession, user: User) -> MeResponse:
    games = (await db.execute(
        select(Game)
        .where(Game.owner_user_id == user.id)
        .where(Game.status.in_([
            GameStatus.GENERATING.value,
            GameStatus.READY.value,
            GameStatus.ACTIVE.value,
        ]))
        .order_by(Game.updated_at.desc())
        .limit(20)
    )).scalars().all()

    return MeResponse(
        user_id=user.id,
        email=user.email,
        is_guest=user.is_guest,
        active_games=[
            GameSummary(
                id=g.id, theme_summary=g.theme_summary, status=GameStatus(g.status),
                current_player_index=g.current_player_index, turn_number=g.turn_number,
                updated_at=g.updated_at,
            ) for g in games
        ],
    )
```

**Responses:**
- `200 OK` — `MeResponse { user_id, email, is_guest, active_games: [...] }`. `active_games` capped at 20 most-recent non-terminal games.

### 12.4.7 `POST /api/games`

**Auth:** guest-or-auth. **Rate limit:** `deck-gen` bucket (per-user 10/day + global budget breaker). **CSRF:** required.

```python
# routes/games.py
@router.post("/api/games", status_code=202)
async def create_game(
    req: CreateGameRequest,
    background_tasks: BackgroundTasks,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_async_session)],
    _csrf: Annotated[None, Depends(require_client_header)],
    _rl: Annotated[None, Depends(require_deck_gen_rate_limit)],
) -> CreateGameResponse:
    game_id = await generation_pipeline.create_game(
        db, theme_input=req.theme, user_id=user.id,
        player_name=req.player_name,
        player_class_preference=req.player_class_preference,
    )
    background_tasks.add_task(generation_pipeline.run_generation, game_id)
    return CreateGameResponse(
        game_id=game_id,
        status=GameStatus.GENERATING,
        stream_url=f"/api/games/{game_id}/deck-stream",
    )
```

**Responses:**
- `202 Accepted` — game row created in `generating` state. Body = `CreateGameResponse`. Client opens SSE to `stream_url`.
- `422` — validation (prompt too short, motifs > 5, etc.).
- `429` — per-user deck-gen limit hit (with `retry_after`).
- `503` — daily LLM budget exceeded or provider unhealthy.

### 12.4.8 `GET /api/games/{game_id}`

**Auth:** must own game. **Rate limit:** none. **CSRF:** not required.

```python
@router.get("/api/games/{game_id}")
async def get_game(
    game_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_async_session)],
) -> GameStateResponse:
    state = await engine_game.load_game_for_user(db, game_id, user.id)
    return game_state_to_response(state)
```

**Responses:**
- `200 OK` — full `GameStateResponse` including turn history.
- `404 Not Found` — game doesn't exist (or doesn't belong to this user — same response on purpose, no enumeration leak).
- `403 Forbidden` — *actually* returned only when the game exists but belongs to someone else and the design needs to distinguish for UX; v1 collapses both to 404. (Flag in §12.5.)

**Cache headers:** `Cache-Control: no-store`. Game state mutates constantly; stale UI is worse than re-fetching.

### 12.4.9 `GET /api/games/{game_id}/deck-stream`

**Auth:** must own game. **Rate limit:** none. **CSRF:** not required (GET, read-only, and cross-origin SSE from other origins is already CORS-blocked).

This endpoint has its own section — see §12.10.

### 12.4.10 `POST /api/games/{game_id}/roll-dice`

**Auth:** must own game. **Rate limit:** none (dice rolls are free). **CSRF:** required.

```python
@router.post("/api/games/{game_id}/roll-dice")
async def roll_dice(
    game_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_async_session)],
    _csrf: Annotated[None, Depends(require_client_header)],
) -> RollDiceResponse:
    dice = await engine_game.roll_dice(db, game_id, user.id)
    return RollDiceResponse(dice_roll=dice, phase=GamePhase.CARD)
```

**Responses:**
- `200 OK` — dice rolled; phase now `card`.
- `404` — game not found.
- `409 Conflict` — wrong phase, wrong player, or game ended. `ErrorResponse { error_code: "invalid_state", message: "Not in roll phase" }`.

### 12.4.11 `POST /api/games/{game_id}/end-turn`

**Auth:** must own game. **Rate limit:** `narrative` bucket (implicit via the per-turn-narrative LLM call). **CSRF:** required.

```python
@router.post("/api/games/{game_id}/end-turn")
async def end_turn(
    game_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_async_session)],
    _csrf: Annotated[None, Depends(require_client_header)],
    _rl: Annotated[None, Depends(require_narrative_rate_limit)],
) -> EndTurnResponse:
    return await engine_game.commit_turn(db, game_id, user.id)
```

**Responses:**
- `200 OK` — `EndTurnResponse { human_event, ai_events, new_state }`.
- `404` — game not found.
- `409` — wrong phase or no pending dice.
- `429` — narrative rate limit.
- `503` — provider unhealthy or budget exceeded *mid-game*. Special handling: turn has already mutated state in memory but `commit_turn` rolled back; user can retry the same commit later.

## 12.5 Error-code taxonomy

Every `error_code` the v1 API emits. Frontend maps these to user-visible messages.

| Code | HTTP | Where | Meaning |
|---|---|---|---|
| `validation_failed` | 422 | any | Pydantic request-body validation failed; field-level details in `message` |
| `csrf_required` | 400 | any mutating | `X-Deckgen-Client` header missing or wrong |
| `rate_limited` | 429 | auth/games | Per-user bucket exceeded; `retry_after` set |
| `budget_exceeded` | 503 | games (LLM calls) | Daily LLM budget breaker open; `retry_after` set to midnight UTC |
| `provider_unhealthy` | 503 | games (LLM calls) | LLM provider failure breaker open; `retry_after` = 60 |
| `invalid_token` | 400 | auth/verify | Magic-link token invalid, expired, or consumed |
| `email_send_failed` | 500 | auth/login | Resend API failed; insert was rolled back, user can retry |
| `game_not_found` | 404 | games/* | Game ID unknown OR not owned by requester (no distinction, prevents enumeration) |
| `invalid_state` | 409 | games/* | Wrong phase, wrong player, or game already ended |
| `session_invalid` | 401 | any authed | Session cookie points to deleted user, or Redis session missing |
| `auth_required` | 403 | any authenticated-only route | Guest session tried to access a registered-only resource (v1 has no such routes, reserved for v2 admin) |
| `internal_error` | 500 | catch-all | Unhandled exception; request ID echoed for debugging |

**Deliberate collapses** (different conditions, same code):
- `game_not_found` covers both "doesn't exist" and "belongs to another user." Enumeration defense.
- `invalid_token` covers "bad format," "not found," "expired," and "already consumed." Enumeration defense + timing hardening.
- `rate_limited` is generic across all buckets; `message` field distinguishes for UX.

## 12.6 FastAPI app wiring

```python
# main.py — the whole thing

from contextlib import asynccontextmanager
from fastapi import FastAPI
from deckgen.config import settings
from deckgen.db import engine, dispose_engine
from deckgen.redis_client import redis, close_redis
from deckgen.llm.prompts import warm_prompts
from deckgen.middleware import (
    request_id_middleware, guest_session_middleware, logging_middleware,
)
from deckgen.routes import auth, games, stream, health
from deckgen.exception_handlers import install_exception_handlers


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    await redis.ping()                            # fail-fast if Redis unreachable
    async with engine.begin() as conn:
        await conn.execute(text("SELECT 1"))      # fail-fast if Postgres unreachable
    warm_prompts()                                # load all .j2 templates into memory
    yield
    # Shutdown
    await dispose_engine()
    await close_redis()


app = FastAPI(
    lifespan=lifespan,
    title="DeckGen RPG API",
    version="1.0",
    docs_url="/api/docs" if settings.ENV == "development" else None,
    openapi_url="/api/openapi.json" if settings.ENV == "development" else None,
)

# --- Middleware: registered LAST-added = FIRST-called (FastAPI convention) ---
# Order we want on request path: CORS → request_id → logging → guest_session
# So we add them in reverse.
app.add_middleware(BaseHTTPMiddleware, dispatch=guest_session_middleware)
app.add_middleware(BaseHTTPMiddleware, dispatch=logging_middleware)
app.add_middleware(BaseHTTPMiddleware, dispatch=request_id_middleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "X-Deckgen-Client", "Last-Event-ID"],
    expose_headers=["X-Request-Id"],
    max_age=86400,
)

install_exception_handlers(app)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(games.router)
app.include_router(stream.router)
```

## 12.7 Middleware stack

Request path, top to bottom:

```
  Client request
       │
       ▼
┌─────────────────────────┐
│ CORS middleware         │  reject origins not in allowlist; short-circuit preflight
└─────────────────────────┘
       │
       ▼
┌─────────────────────────┐
│ request_id middleware   │  read X-Request-Id or generate; bind to structlog context
└─────────────────────────┘
       │
       ▼
┌─────────────────────────┐
│ logging middleware      │  log.info("http.request.start", method, path, request_id)
└─────────────────────────┘
       │
       ▼
┌─────────────────────────┐
│ guest_session middleware│  read cookie; resolve or issue guest; attach request.state.session
└─────────────────────────┘  (skip list: /health, /ready, /api/auth/*, OPTIONS)
       │
       ▼
┌─────────────────────────┐
│ Route handler           │  dependencies run here: current_user, require_client_header,
│                         │                         require_*_rate_limit
└─────────────────────────┘
       │
       ▼
┌─────────────────────────┐
│ Response postprocess    │  Set-Cookie if session changed; sliding-window EXPIRE;
│ (guest_session exit)    │  log.info("http.request.end", status, duration_ms)
└─────────────────────────┘
       │
       ▼
┌─────────────────────────┐
│ CORS postprocess        │  attach Access-Control-* response headers
└─────────────────────────┘
       │
       ▼
   Client response
```

**Rate limiting is a dependency, not a middleware.** Reasoning: only some routes are rate-limited (deck-gen, narrative, login, verify), with different buckets per route. Expressing that as per-route `Depends(require_*_rate_limit)` is clearer than a middleware that reads a route-to-bucket map.

**CSRF is a dependency, not a middleware.** Same reasoning — only mutating routes need it, it's cleaner per-route.

## 12.8 Global exception handlers

One registered handler per error-producing class. Every one emits the uniform `ErrorResponse` shape.

```python
# exception_handlers.py

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from deckgen.llm.errors import (
    LLMBudgetExceededError, LLMProviderUnhealthyError,
    LLMTimeoutError, LLMGenerationError,
)
from deckgen.generation.pipeline import SanityCheckFailed
from deckgen.schemas.api import ErrorResponse


def _err(status: int, code: str, message: str, request_id: str,
         retry_after: int | None = None) -> JSONResponse:
    body = ErrorResponse(
        error_code=code, message=message,
        request_id=request_id, retry_after=retry_after,
    )
    headers = {"X-Request-Id": request_id}
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(status_code=status, content=body.model_dump(), headers=headers)


def install_exception_handlers(app: FastAPI) -> None:

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        message = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
            for e in exc.errors()[:3]
        )
        return _err(422, "validation_failed", message, request.state.request_id)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        # HTTPException carries status_code + detail; we pack detail into message
        # and derive error_code from status_code when not provided
        code = _default_code_for_status(exc.status_code)
        return _err(exc.status_code, code, str(exc.detail), request.state.request_id)

    @app.exception_handler(LLMBudgetExceededError)
    async def _budget(request: Request, exc: LLMBudgetExceededError):
        return _err(503, "budget_exceeded",
                    "Daily generation budget reached. Try again after midnight UTC.",
                    request.state.request_id, retry_after=exc.retry_after_s)

    @app.exception_handler(LLMProviderUnhealthyError)
    async def _unhealthy(request: Request, exc: LLMProviderUnhealthyError):
        return _err(503, "provider_unhealthy",
                    "Our narrative engine is temporarily unavailable.",
                    request.state.request_id, retry_after=exc.retry_after_s)

    @app.exception_handler(LLMTimeoutError)
    async def _timeout(request: Request, exc: LLMTimeoutError):
        return _err(504, "llm_timeout",
                    "The narrative engine took too long. Try again.",
                    request.state.request_id)

    @app.exception_handler(LLMGenerationError)
    async def _gen(request: Request, exc: LLMGenerationError):
        return _err(502, "llm_failure",
                    "The narrative engine couldn't complete your request.",
                    request.state.request_id)

    @app.exception_handler(SanityCheckFailed)
    async def _sanity(request: Request, exc: SanityCheckFailed):
        return _err(502, exc.code, exc.user_message, request.state.request_id)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        logger.exception("http.unhandled", request_id=request.state.request_id)
        return _err(500, "internal_error",
                    "An unexpected error occurred.",
                    request.state.request_id)


def _default_code_for_status(status: int) -> str:
    return {
        400: "bad_request", 401: "session_invalid", 403: "auth_required",
        404: "not_found", 409: "invalid_state", 429: "rate_limited",
    }.get(status, "error")
```

The handlers are registered in order-of-specificity — the catch-all `Exception` handler last, specific LLM errors before the generic `HTTPException` handler.

## 12.9 Request-ID propagation

```python
# middleware/request_id.py

import uuid
import structlog
from starlette.types import ASGIApp, Receive, Scope, Send

REQUEST_ID_HEADER = "x-request-id"


async def request_id_middleware(request, call_next):
    incoming = request.headers.get(REQUEST_ID_HEADER)
    rid = incoming if _valid_request_id(incoming) else f"req_{uuid.uuid4().hex[:16]}"
    request.state.request_id = rid

    # Bind to structlog context for the lifetime of this request
    structlog.contextvars.bind_contextvars(request_id=rid)
    try:
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response
    finally:
        structlog.contextvars.clear_contextvars()


def _valid_request_id(value: str | None) -> bool:
    # Accept client-supplied IDs only if they look safe (alphanumeric + dash/underscore,
    # 8-64 chars). Rejects injected garbage in logs.
    return bool(value) and 8 <= len(value) <= 64 and all(
        c.isalnum() or c in "-_" for c in value
    )
```

**Propagation path:**
1. Middleware generates/accepts the ID, attaches to `request.state.request_id`.
2. `structlog.contextvars` makes it available to every `log.info(...)` inside this request without explicit passing.
3. LLM client reads `_current_request_id()` (a contextvar helper) and includes in `llm.call` structured log events — ties LLM cost to user action.
4. Exception handlers echo in every error body.
5. Every response carries `X-Request-Id` in headers.

A user reporting a bug can include their request ID from any error screen; the solo dev can grep logs and find every event from that request in one query.

## 12.10 SSE endpoint specifics

`GET /api/games/{game_id}/deck-stream` is the only streaming endpoint and has different semantics from the rest of the API.

**Auth:** session cookie (guest or authenticated). Browser EventSource API automatically sends cookies on same-origin SSE; for cross-origin it requires `withCredentials: true`, which our frontend `api/stream.ts` sets.

**CORS with credentialed SSE:** the preflight is the standard OPTIONS → GET. The key CORS config for this endpoint is that `Access-Control-Allow-Origin` must be an explicit origin (not `*`), which our global allowlist already enforces.

**Ownership gate:**
```python
# routes/stream.py
@router.get("/api/games/{game_id}/deck-stream")
async def deck_stream(
    game_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_async_session)],
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    # Verify ownership before opening the stream
    game = await db.get(Game, game_id)
    if game is None or game.owner_user_id != user.id:
        raise HTTPException(404, "game_not_found")
    # ... (implementation in §9.11)
```

**Error semantics.** Unlike JSON endpoints, a stream that's already opened cannot return an HTTP error body if something goes wrong mid-generation. The convention:
- **Before stream opens:** return a normal JSON error (404, 403, 429).
- **After stream opens:** emit `event: error\ndata: {"error_code": "...", "message": "..."}\n\n` as a terminal frame. Client listens for this event type and shows an error screen.

**Reconnection:**
- EventSource natively reconnects on transport errors.
- The client includes `Last-Event-ID` header; backend resumes from that position using Redis stream `XREAD STREAMS stream:{game_id} {last_event_id}`.
- Duplicate events on reconnect are client-side deduplicated by event ID (the Redis stream entry ID is globally unique).

**Keepalive:** every 10 seconds of no upstream activity, emit `: keepalive\n\n` (SSE comment) to prevent proxies from killing the connection.

**Max duration:** backend times out the SSE loop at 5 minutes of idle. Generation completes in under 60s typical; 5 minutes is generous. Client reconnects if it genuinely takes longer.

## 12.11 Health and readiness endpoints

**Split rationale:**
- `/health` (liveness) — is the process running? Used by the orchestrator to decide if the container should be restarted. Returns `200` even if dependencies are down — restarting won't fix a broken DB.
- `/ready` (readiness) — is the process ready to serve traffic? Used by the orchestrator to decide whether to send requests. Returns `503` if DB or Redis is unreachable, pulling the container out of the load balancer until dependencies recover.

Both are unauthenticated, both are outside the rate-limit middleware, both are in the skip-list for guest-session creation. Polling rates are typically 10s (orchestrator default); at that rate the `/ready` checks are a negligible load on DB/Redis.

**Response shapes** kept minimal:
```json
// GET /health → 200
{"status": "ok"}

// GET /ready → 200
{"status": "ready"}

// GET /ready → 503
{"status": "not_ready", "reason": "connection to redis failed"}
```

No Pydantic schemas for these — they're operational, not app-facing.


