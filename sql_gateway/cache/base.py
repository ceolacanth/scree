"""Abstract cache backend interface."""

from __future__ import annotations

import abc
from typing import Any


class CacheBackend(abc.ABC):
    """Minimal key-value store interface used by CacheManager."""

    @abc.abstractmethod
    async def get(self, key: str) -> Any | None:
        """Return cached value or None if not found / expired."""

    @abc.abstractmethod
    async def set(self, key: str, value: Any, ttl: int) -> None:
        """Store *value* under *key* with a TTL in seconds."""

    @abc.abstractmethod
    async def delete(self, key: str) -> None:
        """Remove *key* from the cache."""

    @abc.abstractmethod
    async def clear(self) -> None:
        """Evict all cached entries."""

    @abc.abstractmethod
    async def close(self) -> None:
        """Release any held resources (connections, etc.)."""
