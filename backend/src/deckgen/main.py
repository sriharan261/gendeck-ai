"""FastAPI application factory (§12.6)."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware

from deckgen.config import settings
from deckgen.db import dispose_engine, engine
from deckgen.exception_handlers import install_exception_handlers
from deckgen.middleware import (
    guest_session_middleware,
    logging_middleware,
    request_id_middleware,
)
from deckgen.middleware.cors import (
    ALLOWED_HEADERS,
    ALLOWED_METHODS,
    EXPOSED_HEADERS,
    MAX_AGE,
)
from deckgen.logging_setup import configure_logging
from deckgen.redis_client import close_redis, get_redis
from deckgen.routes import auth, games, health, stream
from deckgen.sentry_setup import configure_sentry


@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- Startup ---
    configure_sentry()
    configure_logging()
    redis = get_redis()
    await redis.ping()                          # fail-fast if Redis unreachable
    async with engine.begin() as conn:
        await conn.execute(text("SELECT 1"))    # fail-fast if Postgres unreachable
    yield
    # --- Shutdown ---
    await dispose_engine()
    await close_redis()


app = FastAPI(
    lifespan=lifespan,
    title="DeckGen RPG API",
    version="1.0",
    docs_url="/api/docs" if settings.is_development else None,
    openapi_url="/api/openapi.json" if settings.is_development else None,
)

# ---------------------------------------------------------------------------
# Middleware
# Registered LAST-added = FIRST-called in Starlette.
# Desired request order: CORS → request_id → logging → guest_session
# So we add them in reverse: guest_session first, CORS last.
# ---------------------------------------------------------------------------
app.add_middleware(BaseHTTPMiddleware, dispatch=guest_session_middleware)
app.add_middleware(BaseHTTPMiddleware, dispatch=logging_middleware)
app.add_middleware(BaseHTTPMiddleware, dispatch=request_id_middleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=ALLOWED_METHODS,
    allow_headers=ALLOWED_HEADERS,
    expose_headers=EXPOSED_HEADERS,
    max_age=MAX_AGE,
)

# ---------------------------------------------------------------------------
# Exception handlers
# ---------------------------------------------------------------------------
install_exception_handlers(app)

# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(games.router)
app.include_router(stream.router)
