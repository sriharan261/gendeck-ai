"""Resend email integration — single public function.

Only call site: auth/magic_link.py during magic-link issuance.
All configuration comes from settings; no other module imports httpx.
"""

import logging

import httpx

from deckgen.config import settings

RESEND_EMAILS_URL = "https://api.resend.com/emails"

logger = logging.getLogger(__name__)


async def send_magic_link_email(to_email: str, token: str) -> None:
    """Send a magic-link sign-in email via Resend. Raises on non-2xx response.
    In development mode, logs the link to stdout instead of sending email."""
    link = f"{settings.magic_link_base_url}?token={token}"
    plain = (
        f"Click the link below to sign in to DeckGen RPG:\n\n"
        f"{link}\n\n"
        f"This link expires in {settings.magic_link_expiry_minutes} minutes. "
        f"If you didn't request this, you can safely ignore it."
    )
    html = (
        f"<p>Click the link below to sign in to <strong>DeckGen RPG</strong>:</p>"
        f'<p><a href="{link}">{link}</a></p>'
        f"<p>This link expires in {settings.magic_link_expiry_minutes} minutes. "
        f"If you didn't request this, you can safely ignore this email.</p>"
    )

    if settings.is_development:
        logger.warning(
            "\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "  DEV MAGIC LINK — copy this into your browser:\n"
            f"  {link}\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        return

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            RESEND_EMAILS_URL,
            headers={
                "Authorization": f"Bearer {settings.resend_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "from": settings.magic_link_from_email,
                "to": [to_email],
                "subject": "Sign in to DeckGen RPG",
                "text": plain,
                "html": html,
            },
        )
        resp.raise_for_status()
