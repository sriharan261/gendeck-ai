"""Sentry integration (§14.9).

Env-var gated — if SENTRY_DSN is empty, no init happens and no network
traffic to Sentry occurs.
"""

import sentry_sdk
from sentry_sdk.integrations.asyncio import AsyncioIntegration
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration

from deckgen.config import settings


def configure_sentry() -> None:
    """Call once at app startup. No-op if SENTRY_DSN is unset."""
    if not settings.sentry_dsn:
        return
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.env,
        integrations=[
            FastApiIntegration(),
            SqlalchemyIntegration(),
            AsyncioIntegration(),
        ],
        traces_sample_rate=0.1,
        send_default_pii=False,
    )
