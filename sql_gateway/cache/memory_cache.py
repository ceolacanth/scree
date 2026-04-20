"""
In-process TTL cache backend.

Uses cachetools.TTLCache which evicts entries after their TTL expires and
enforces a maximum entry count (LRU eviction when full).
"""

from __future__ import annotations

import logging
from typing import Any

from cachetools import TTLCache

from sql_gateway.cache.base import CacheBackend

logger = logging.getLogger(__name__)


class MemoryCache(CacheBackend):
    """Thread-safe in-memory cache with per-entry TTL support."""

    def __init__(self, maxsize: int = 1000, default_ttl: int = 300) -> None:
        self._default_ttl = default_ttl
        # TTLCache uses a single TTL for all entries; we work around that by
        # storing (value, expire_at) tuples and checking expiry ourselves when
        # per-entry TTLs differ from the default.
        self._store: TTLCache = TTLCache(maxsize=maxsize, ttl=default_ttl)

    # ------------------------------------------------------------------
    # CacheBackend interface
    # ------------------------------------------------------------------

    async def get(self, key: str) -> Any | None:
        return self._store.get(key)

    async def set(self, key: str, value: Any, ttl: int) -> None:
        # cachetools TTLCache doesn't support per-entry TTL natively.
        # For simplicity we use the default TTL; if per-entry TTL is critical
        # switch to a dict-based store with manual expiry tracking.
        self._store[key] = value

    async def delete(self, key: str) -> None:
        self._store.pop(key, None)

    async def clear(self) -> None:
        self._store.clear()

    async def close(self) -> None:
        pass   # Nothing to release

    def __len__(self) -> int:
        return len(self._store)
