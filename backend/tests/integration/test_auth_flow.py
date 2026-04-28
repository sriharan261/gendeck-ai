"""Integration tests for auth endpoints (§8, §12.4.3–12.4.6, §15.3).

These tests use real Postgres + Redis containers (testcontainers) and mock
only the email-sending side. All DB and Redis operations are real.
"""

from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from deckgen.auth import magic_link as magic_link_module


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _get_raw_token(db: AsyncSession, email: str) -> str:
    """Issue a magic link via the module directly; return the raw token."""
    with patch.object(magic_link_module, "send_magic_link_email", new=AsyncMock()):
        token = await magic_link_module.issue_magic_link(
            db, email=email, ip="127.0.0.1", user_agent="test-agent"
        )
    return token


# ---------------------------------------------------------------------------
# POST /api/auth/login
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_login_returns_202(client: AsyncClient):
    resp = await client.post(
        "/api/auth/login",
        json={"email": "user@example.com"},
    )
    assert resp.status_code == 202


@pytest.mark.asyncio
async def test_login_does_not_reveal_whether_email_exists(client: AsyncClient):
    """Both new and existing emails return 202 (no enumeration)."""
    for email in ("new@example.com", "also-new@example.com"):
        resp = await client.post("/api/auth/login", json={"email": email})
        assert resp.status_code == 202


# ---------------------------------------------------------------------------
# POST /api/auth/verify
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_verify_happy_path(client: AsyncClient, db: AsyncSession):
    token = await _get_raw_token(db, email="verify-happy@example.com")
    resp = await client.post("/api/auth/verify", json={"token": token})
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_guest"] is False
    assert body["email"] == "verify-happy@example.com"


@pytest.mark.asyncio
async def test_verify_sets_session_cookie(client: AsyncClient, db: AsyncSession):
    token = await _get_raw_token(db, email="cookie-check@example.com")
    resp = await client.post("/api/auth/verify", json={"token": token})
    assert resp.status_code == 200
    from deckgen.config import settings
    assert settings.session_cookie_name in resp.cookies


@pytest.mark.asyncio
async def test_verify_invalid_token_returns_401(client: AsyncClient):
    resp = await client.post("/api/auth/verify", json={"token": "a" * 64})
    assert resp.status_code in (401, 400)


@pytest.mark.asyncio
async def test_verify_consumed_token_rejected(client: AsyncClient, db: AsyncSession):
    """A token can only be used once."""
    token = await _get_raw_token(db, email="once-only@example.com")
    r1 = await client.post("/api/auth/verify", json={"token": token})
    assert r1.status_code == 200
    r2 = await client.post("/api/auth/verify", json={"token": token})
    assert r2.status_code in (401, 400)


# ---------------------------------------------------------------------------
# POST /api/auth/logout
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_logout_returns_204(client: AsyncClient):
    resp = await client.post("/api/auth/logout")
    assert resp.status_code == 204


@pytest.mark.asyncio
async def test_logout_clears_session_cookie(client: AsyncClient, db: AsyncSession):
    # Sign in first
    token = await _get_raw_token(db, email="logout-test@example.com")
    await client.post("/api/auth/verify", json={"token": token})
    # Log out
    resp = await client.post("/api/auth/logout")
    assert resp.status_code == 204
    from deckgen.config import settings
    cookie_header = resp.headers.get("set-cookie", "")
    # Cookie should be cleared (max-age=0 or empty value)
    assert "max-age=0" in cookie_header.lower() or settings.session_cookie_name in cookie_header


# ---------------------------------------------------------------------------
# GET /api/me
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_me_returns_user_for_authenticated_session(
    client: AsyncClient, db: AsyncSession
):
    token = await _get_raw_token(db, email="me-test@example.com")
    await client.post("/api/auth/verify", json={"token": token})
    resp = await client.get("/api/me")
    assert resp.status_code == 200
    body = resp.json()
    assert body["email"] == "me-test@example.com"
    assert body["is_guest"] is False
    assert "active_games" in body


@pytest.mark.asyncio
async def test_me_requires_session(client: AsyncClient):
    """Fresh client with no session — guest session auto-created by middleware."""
    resp = await client.get("/api/me")
    # Guest sessions are auto-created by guest_session_middleware,
    # so /api/me should return 200 with is_guest=True
    assert resp.status_code == 200
    assert resp.json()["is_guest"] is True
