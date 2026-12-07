from __future__ import annotations

import json
import logging
from typing import Any

import redis.asyncio as redis_async
from redis.asyncio import Redis

from app.config import settings

logger = logging.getLogger(__name__)

_client: Redis | None = None


async def init_redis() -> Redis:
    """Create the singleton client and verify connectivity. Idempotent."""
    global _client
    if _client is None:
        _client = redis_async.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=5,
            health_check_interval=30,
        )
        await _client.ping()
        logger.info("redis connected", extra={"url": settings.redis_url})
    return _client


async def close_redis() -> None:
    """Close the pool. Idempotent."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
        logger.info("redis closed")


def get_client() -> Redis:
    """Return the shared client. Call init_redis() first (done in lifespan)."""
    if _client is None:
        raise RuntimeError("Redis not initialized; call init_redis() in app startup.")
    return _client


# --- Generic helpers ---------------------------------------------------------

async def ping() -> bool:
    try:
        return bool(await get_client().ping())
    except Exception as exc:
        logger.error("redis ping failed", extra={"error": str(exc)})
        return False


async def set_json(key: str, value: Any, *, ex: int | None = None) -> None:
    """Store a JSON-serializable value. `ex` is TTL seconds (None = no expiry)."""
    await get_client().set(key, json.dumps(value), ex=ex)


async def get_json(key: str) -> Any | None:
    """Return the decoded JSON at `key`, or None if the key is missing."""
    raw = await get_client().get(key)
    if raw is None:
        return None
    return json.loads(raw)


async def delete(*keys: str) -> int:
    """Delete one or more keys; returns how many actually existed."""
    if not keys:
        return 0
    return await get_client().delete(*keys)


async def xadd_event(stream: str, fields: dict[str, Any], *, maxlen: int | None = None) -> str:
    """Append an event to a Redis Stream. Non-string values are JSON-encoded."""
    encoded = {k: (v if isinstance(v, str) else json.dumps(v)) for k, v in fields.items()}
    return await get_client().xadd(stream, encoded, maxlen=maxlen, approximate=True)
