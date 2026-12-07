"""Кэш счётчиков страницы наблюдения в Valkey (общий для правки шаблонов и чтения)."""

import json
import logging

from app.core.valkey import valkey

logger = logging.getLogger(__name__)

WATCH_SUMMARY_CACHE_KEY = "watch:summary"
WATCH_PATTERN_COUNTS_CACHE_KEY = "watch:pattern_counts"
WATCH_CACHE_TTL_SECONDS = 60


async def invalidate_watch_cache() -> None:
    """Сбросить кэш счётчиков страницы наблюдения (после правки шаблонов)."""
    try:
        await valkey.delete(WATCH_SUMMARY_CACHE_KEY, WATCH_PATTERN_COUNTS_CACHE_KEY)
    except Exception:
        logger.warning("Failed to invalidate watch cache", exc_info=True)


async def cached_json(key: str) -> dict | list | None:
    try:
        raw = await valkey.get(key)
    except Exception:
        logger.warning("Failed to read watch cache key %s", key, exc_info=True)
        return None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


async def store_json(key: str, value: dict | list) -> None:
    try:
        await valkey.set(key, json.dumps(value, default=str), ex=WATCH_CACHE_TTL_SECONDS)
    except Exception:
        logger.warning("Failed to store watch cache key %s", key, exc_info=True)
