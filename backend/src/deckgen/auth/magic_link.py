"""Magic-link issuance and verification (§8.3, §8.4).

Two public functions:
  issue_magic_link(db, email, ip, user_agent) -> raw_token
  verify_magic_link(db, token, ip) -> User

Rate-limiting is enforced inline via Redis counters.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from deckgen.config import settings
from deckgen.email.resend import send_magic_link_email
from deckgen.models.magic_link import MagicLink
from deckgen.models.user import User
from deckgen.redis_client import get_redis
from deckgen.schemas.ids import uuid_v7


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Rate limiters
# ---------------------------------------------------------------------------

async def _check_login_rate_limits(ip: str, email: str) -> None:
    redis = get_redis()
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    hour = now.strftime("%Y-%m-%dT%H")
    ip_hash = _sha256_hex(ip)[:16] if ip else "unknown"

    # 20 / day / IP
    ip_key = f"rl:login:ip:{ip_hash}:{today}"
    ip_count = await redis.incr(ip_key)
    if ip_count == 1:
        await redis.expire(ip_key, 86400)
    if ip_count > 20:
        raise HTTPException(429, detail={"error_code": "rate_limited", "retry_after": 3600})

    # 5 / hour / email
    email_key = f"rl:login:email:{email.lower()}:{hour}"
    email_count = await redis.incr(email_key)
    if email_count == 1:
        await redis.expire(email_key, 3600)
    if email_count > 5:
        raise HTTPException(429, detail={"error_code": "rate_limited", "retry_after": 3600})


async def _check_verify_rate_limits(token: str, ip: str) -> None:
    redis = get_redis()
    hour = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")
    token_prefix = _sha256_hex(token)[:16]
    ip_hash = _sha256_hex(ip)[:16] if ip else "unknown"

    # 10 / hour / token-prefix
    token_key = f"rl:verify:token:{token_prefix}:{hour}"
    token_count = await redis.incr(token_key)
    if token_count == 1:
        await redis.expire(token_key, 3600)
    if token_count > 10:
        raise HTTPException(429, detail={"error_code": "rate_limited", "retry_after": 3600})

    # 50 / hour / IP
    ip_key = f"rl:verify:ip:{ip_hash}:{hour}"
    ip_count = await redis.incr(ip_key)
    if ip_count == 1:
        await redis.expire(ip_key, 3600)
    if ip_count > 50:
        raise HTTPException(429, detail={"error_code": "rate_limited", "retry_after": 3600})


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------

async def issue_magic_link(
    db: AsyncSession,
    email: str,
    ip: str = "",
    user_agent: str = "",
) -> str:
    """Issue a magic link for the given email address.
    Returns the raw token (only place it exists outside memory).
    Rate limits enforced before any DB work."""
    await _check_login_rate_limits(ip, email)

    # 1. Find or create user (always succeeds — no email-enumeration branch)
    result = await db.execute(
        select(User).where(
            User.email == email.lower(),
            User.deleted_at.is_(None),
        )
    )
    user = result.scalar_one_or_none()
    if user is None:
        user = User(
            id=uuid_v7(),
            email=email.lower(),
            is_guest=False,
            is_admin=False,
        )
        db.add(user)
        await db.flush()

    # 2. Invalidate any unconsumed tokens for this user
    await db.execute(
        update(MagicLink)
        .where(MagicLink.user_id == user.id, MagicLink.consumed_at.is_(None))
        .values(consumed_at=datetime.now(timezone.utc))
    )

    # 3. Generate token — 256 bits, stored only as sha256
    token = secrets.token_hex(32)          # 64 hex chars
    token_hash = _sha256_hex(token)
    expires_at = datetime.now(timezone.utc) + timedelta(
        minutes=settings.magic_link_expiry_minutes
    )

    link_row = MagicLink(
        id=uuid_v7(),
        user_id=user.id,
        token_hash=token_hash,
        expires_at=expires_at,
        ip_address=ip or None,
        user_agent=(user_agent[:500] if user_agent else None),
    )
    db.add(link_row)
    await db.commit()

    # 4. Send email — clean up orphaned token on failure
    try:
        await send_magic_link_email(to_email=email, token=token)
    except Exception:
        await db.delete(link_row)
        await db.commit()
        raise HTTPException(
            500,
            detail={"error_code": "email_send_failed", "message": "Please try again."},
        )

    return token


async def verify_magic_link(
    db: AsyncSession,
    token: str,
    ip: str = "",
) -> User:
    """Verify a magic-link token. Atomic consume — no double-use possible.
    Returns the verified User on success; raises 400 on any invalid case
    (expired, already used, or not found — single response avoids info leak)."""
    await _check_verify_rate_limits(token, ip)

    token_hash = _sha256_hex(token)

    # Atomic verify-and-consume
    result = await db.execute(
        update(MagicLink)
        .where(
            MagicLink.token_hash == token_hash,
            MagicLink.consumed_at.is_(None),
            MagicLink.expires_at > datetime.now(timezone.utc),
        )
        .values(consumed_at=datetime.now(timezone.utc))
        .returning(MagicLink.user_id)
    )
    row = result.fetchone()
    if row is None:
        raise HTTPException(400, detail={"error_code": "invalid_token"})

    user_id = row[0]
    await db.commit()

    user = await db.get(User, user_id)
    if user is None or user.deleted_at is not None:
        raise HTTPException(400, detail={"error_code": "invalid_token"})

    return user
