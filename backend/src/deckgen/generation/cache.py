"""Prompt-hash deck cache backed by Redis.

Cache key: sha256(theme.cache_key_material() + "|" + model_string)
TTL: LLM_CACHE_TTL_DAYS (default 30 days)

IDs are reissued on every read so two concurrent games that hit the same
cached deck don't share card UUIDs (see §9.10 rationale).
"""

import hashlib
from typing import Optional

from deckgen.config import settings
from deckgen.redis_client import get_redis
from deckgen.schemas.card import GeneratedDeck
from deckgen.schemas.ids import uuid_v7
from deckgen.schemas.theme import NormalizedTheme


def _cache_key(theme: NormalizedTheme, model: str) -> str:
    material = theme.cache_key_material() + "|" + model
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"deck_cache:{digest}"


async def get(theme: NormalizedTheme, model: str) -> Optional[GeneratedDeck]:
    """Return a cached GeneratedDeck with fresh IDs, or None on miss."""
    redis = get_redis()
    raw = await redis.get(_cache_key(theme, model))
    if raw is None:
        return None
    deck = GeneratedDeck.model_validate_json(raw)
    return _reissue_ids(deck)


async def set(theme: NormalizedTheme, model: str, deck: GeneratedDeck) -> None:
    """Cache a GeneratedDeck. TTL from settings.llm_cache_ttl_days."""
    redis = get_redis()
    await redis.set(
        _cache_key(theme, model),
        deck.model_dump_json(),
        ex=60 * 60 * 24 * settings.llm_cache_ttl_days,
    )


def _reissue_ids(deck: GeneratedDeck) -> GeneratedDeck:
    """Give every card and the deck itself a fresh UUID v7 on cache read.

    Prevents two concurrent games from sharing card IDs when they both
    hit the same cached deck (see §9.10 for full rationale).
    """
    fresh = deck.model_copy(deep=True)
    fresh.id = uuid_v7()
    for card in fresh.cards:
        card.id = uuid_v7()
    return fresh
