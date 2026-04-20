"""
Redis cache backend.

Serialises QueryResult objects with msgpack for compact, fast storage.
Requires the 'redis' extra: pip install sql-gateway[redis]
"""

from __future__ import annotations

import logging
from typing import Any

from sql_gateway.cache.base import CacheBackend

logger = logging.getLogger(__name__)


class RedisCache(CacheBackend):
    """Cache backend backed by a Redis server."""

    def __init__(self, url: str = "redis://localhost:6379/0") -> None:
        self._url = url
        self._client: Any = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def _ensure_client(self) -> None:
        if self._client is not None:
            return
        try:
            import redis.asyncio as aioredis  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "Redis is not installed. Run: pip install sql-gateway[redis]"
            ) from exc
        self._client = aioredis.from_url(self._url, decode_responses=False)
        logger.info("RedisCache connected to %s", self._url)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # ------------------------------------------------------------------
    # CacheBackend interface
    # ------------------------------------------------------------------

    async def get(self, key: str) -> Any | None:
        await self._ensure_client()
        raw = await self._client.get(key)
        if raw is None:
            return None
        return _deserialise(raw)

    async def set(self, key: str, value: Any, ttl: int) -> None:
        await self._ensure_client()
        raw = _serialise(value)
        await self._client.setex(key, ttl, raw)

    async def delete(self, key: str) -> None:
        await self._ensure_client()
        await self._client.delete(key)

    async def clear(self) -> None:
        await self._ensure_client()
        await self._client.flushdb()


# ---------------------------------------------------------------------------
# Serialisation helpers (msgpack)
# ---------------------------------------------------------------------------

def _serialise(value: Any) -> bytes:
    try:
        import msgpack  # type: ignore
        return msgpack.packb(value, use_bin_type=True, default=_default_encode)
    except Exception:
        import pickle
        return pickle.dumps(value)


def _deserialise(raw: bytes) -> Any:
    try:
        import msgpack  # type: ignore
        return msgpack.unpackb(raw, raw=False)
    except Exception:
        import pickle
        return pickle.loads(raw)  # noqa: S301


def _default_encode(obj: Any) -> Any:
    """Fallback encoder for types msgpack doesn't handle natively."""
    import datetime
    if isinstance(obj, (datetime.date, datetime.datetime)):
        return obj.isoformat()
    if isinstance(obj, bytes):
        return obj.decode("utf-8", errors="replace")
    raise TypeError(f"Cannot serialise {type(obj)}")
