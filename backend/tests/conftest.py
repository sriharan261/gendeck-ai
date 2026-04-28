"""Shared test fixtures.

Integration tests use testcontainers to spin up real Postgres + Redis.
Unit tests import this file but only use the fixtures they need.

Fixture hierarchy:
  postgres_url / redis_url  (session-scoped — containers start once per session)
  override_settings         (session-scoped — patches deckgen.config.settings)
  async_engine              (session-scoped — SQLAlchemy engine against test DB)
  db                        (function-scoped — fresh transaction per test)
  client                    (function-scoped — httpx.AsyncClient against TestApp)
  test_user                 (function-scoped — persisted User row)
"""

import asyncio
import uuid
from collections.abc import AsyncGenerator
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from deckgen.models.base import Base
from deckgen.schemas.ids import uuid_v7

# ---------------------------------------------------------------------------
# Containers (session-scoped — start once, reused across all tests)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def postgres_url() -> str:
    """Start a real Postgres container and return its asyncpg URL."""
    try:
        from testcontainers.postgres import PostgresContainer
        with PostgresContainer("postgres:16-alpine") as pg:
            url = pg.get_connection_url().replace("postgresql+psycopg2://", "postgresql+asyncpg://")
            yield url
    except Exception:
        # Fallback to env-var URL (CI provides real services)
        import os
        yield os.environ.get(
            "DATABASE_URL",
            "postgresql+asyncpg://deckgen:deckgen@localhost:5432/deckgen_test",
        )


@pytest.fixture(scope="session")
def redis_url() -> str:
    """Start a real Redis container and return its URL."""
    try:
        from testcontainers.redis import RedisContainer
        with RedisContainer("redis:7-alpine") as rc:
            yield f"redis://{rc.get_container_host_ip()}:{rc.get_exposed_port(6379)}/0"
    except Exception:
        import os
        yield os.environ.get("REDIS_URL", "redis://localhost:6379/1")


# ---------------------------------------------------------------------------
# Settings override
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session", autouse=True)
def override_settings(postgres_url: str, redis_url: str):
    """Patch global settings to point at test containers for the whole session."""
    import deckgen.config as cfg_module
    import deckgen.db as db_module
    import deckgen.redis_client as redis_module

    original_settings = cfg_module.settings

    # Build a patched settings object
    from deckgen.config import Settings
    test_settings = Settings(
        database_url=postgres_url,
        redis_url=redis_url,
        session_secret="test-secret-32-bytes-long-padding",
        llm_api_key="sk-test",
        resend_api_key="re_test",
        magic_link_from_email="test@example.com",
        magic_link_base_url="http://test.local/verify",
        env="development",
        sentry_dsn="",
    )

    with patch.object(cfg_module, "settings", test_settings), \
         patch.object(db_module, "engine", None), \
         patch.object(redis_module, "_redis", None):
        cfg_module.settings = test_settings
        yield test_settings

    cfg_module.settings = original_settings


# ---------------------------------------------------------------------------
# SQLAlchemy engine + session fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def event_loop():
    """Single event loop for the whole test session."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(scope="session")
async def async_engine(postgres_url: str):
    """Session-scoped engine; creates all tables once."""
    engine = create_async_engine(postgres_url, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db(async_engine) -> AsyncGenerator[AsyncSession, None]:
    """Function-scoped session, rolled back after each test."""
    session_factory = async_sessionmaker(
        async_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with session_factory() as session:
        yield session
        await session.rollback()


# ---------------------------------------------------------------------------
# Redis fixture
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def redis_client(redis_url: str):
    """Function-scoped real Redis client."""
    from redis.asyncio import from_url
    client = from_url(redis_url, encoding="utf-8", decode_responses=True)
    yield client
    await client.flushdb()
    await client.aclose()


# ---------------------------------------------------------------------------
# FastAPI TestClient
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def client(db: AsyncSession, redis_client) -> AsyncGenerator[AsyncClient, None]:
    """httpx AsyncClient wired to the FastAPI app with real DB + Redis."""
    from deckgen.main import app
    from deckgen.db import get_async_session
    import deckgen.redis_client as redis_module

    async def _override_db():
        yield db

    app.dependency_overrides[get_async_session] = _override_db

    # Patch Redis singleton for this test
    redis_module._redis = redis_client

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Deckgen-Client": "1"},
    ) as ac:
        yield ac

    app.dependency_overrides.clear()
    redis_module._redis = None


# ---------------------------------------------------------------------------
# Domain object fixtures
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def test_user(db: AsyncSession):
    """A persisted non-guest user."""
    from deckgen.models.user import User

    user = User(
        id=uuid_v7(),
        email="testuser@example.com",
        is_guest=False,
        is_admin=False,
    )
    db.add(user)
    await db.commit()
    return user


@pytest_asyncio.fixture
async def guest_user(db: AsyncSession):
    """A persisted guest user."""
    from deckgen.models.user import User

    user = User(id=uuid_v7(), email=None, is_guest=True, is_admin=False)
    db.add(user)
    await db.commit()
    return user


# ---------------------------------------------------------------------------
# Game-state factory helper
# ---------------------------------------------------------------------------

def make_game_state(
    owner_user_id=None,
    status="active",
    phase="roll",
    round_number=1,
    chapter=1,
    players=None,
    **kwargs,
):
    """Build a minimal in-memory GameState for unit tests (no DB required)."""
    import json
    from pathlib import Path
    from deckgen.schemas.game import GameState, GameStatus, GamePhase, Player, PlayerClass
    from deckgen.schemas.card import GeneratedDeck
    from deckgen.schemas.ids import uuid_v7

    fixture_path = Path(__file__).parent.parent / "fixtures" / "default_deck.json"
    deck = GeneratedDeck.model_validate(json.loads(fixture_path.read_text()))
    for card in deck.cards:
        card.id = uuid_v7()

    if players is None:
        players = [
            Player(id=uuid_v7(), name="Hero", player_class=PlayerClass.WARRIOR,
                   story_points=0, is_human=True, avatar="🧙"),
            Player(id=uuid_v7(), name="Grimshaw", player_class=PlayerClass.WARRIOR,
                   story_points=0, is_human=False, avatar="⚔️",
                   personality="Gruff warrior"),
            Player(id=uuid_v7(), name="Sera", player_class=PlayerClass.ROGUE,
                   story_points=0, is_human=False, avatar="🗡️",
                   personality="Quick rogue"),
            Player(id=uuid_v7(), name="Theron", player_class=PlayerClass.HEALER,
                   story_points=0, is_human=False, avatar="🌿",
                   personality="Gentle healer"),
        ]

    card_order = [str(c.id) for c in deck.cards]

    return GameState(
        id=uuid_v7(),
        owner_user_id=owner_user_id or uuid_v7(),
        status=GameStatus(status),
        phase=GamePhase(phase),
        theme_prompt="test",
        theme_summary="Test adventure",
        deck=deck,
        companions=[p for p in players if not p.is_human],
        players=players,
        current_player_index=0,
        turn_number=0,
        round_number=round_number,
        chapter=chapter,
        chapter_title=deck.chapter_titles[0] if deck.chapter_titles else "Chapter 1",
        card_deck_order=[uuid.UUID(s) for s in card_order],
        **kwargs,
    )
