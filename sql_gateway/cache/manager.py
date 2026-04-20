"""
CacheManager — orchestrates memory and/or Redis caches.

Features
--------
* Generates a stable cache key from the normalised SQL text.
* Tracks per-query hit counts to feed the aggregate detector.
* Supports three cache modes: "memory", "redis", "both".
  In "both" mode reads check memory first then Redis, and writes go to both.
* Respects a configurable list of statement prefixes that are never cached
  (INSERT, UPDATE, DELETE, CREATE, DROP, ALTER).
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections import Counter
from typing import Any

from sql_gateway.backends.base import QueryResult
from sql_gateway.cache.base import CacheBackend
from sql_gateway.cache.memory_cache import MemoryCache
from sql_gateway.config import CacheConfig

logger = logging.getLogger(__name__)


class CacheManager:
    """High-level cache that wraps one or two CacheBackend instances."""

    def __init__(self, config: CacheConfig) -> None:
        self._config = config
        self._memory: MemoryCache | None = None
        self._redis: CacheBackend | None = None
        self._hit_counter: Counter[str] = Counter()   # normalised SQL -> hit count
        self._no_cache_prefixes = tuple(
            p.upper() for p in config.no_cache_prefixes
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        if not self._config.enabled:
            return

        if self._config.backend in ("memory", "both"):
            self._memory = MemoryCache(
                maxsize=self._config.max_memory_entries,
                default_ttl=self._config.ttl_seconds,
            )

        if self._config.backend in ("redis", "both"):
            from sql_gateway.cache.redis_cache import RedisCache
            self._redis = RedisCache(url=self._config.redis_url)

    async def stop(self) -> None:
        if self._redis:
            await self._redis.close()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def is_cacheable(self, sql: str) -> bool:
        """Return True if this SQL statement is eligible for caching."""
        if not self._config.enabled:
            return False
        upper = sql.strip().upper()
        return not any(upper.startswith(p) for p in self._no_cache_prefixes)

    async def get(self, sql: str) -> QueryResult | None:
        """Return a cached result, or None on a miss."""
        if not self.is_cacheable(sql):
            return None

        key = self._make_key(sql)

        # Memory first
        if self._memory is not None:
            result = await self._memory.get(key)
            if result is not None:
                logger.debug("Cache HIT (memory) for key=%s", key[:12])
                self._record_hit(sql)
                return self._deserialise_result(result)

        # Redis fallback
        if self._redis is not None:
            result = await self._redis.get(key)
            if result is not None:
                logger.debug("Cache HIT (redis) for key=%s", key[:12])
                self._record_hit(sql)
                # Warm the memory layer
                if self._memory is not None:
                    await self._memory.set(key, result, self._config.ttl_seconds)
                return self._deserialise_result(result)

        return None

    async def set(self, sql: str, result: QueryResult) -> None:
        """Store *result* in the cache for *sql*."""
        if not self.is_cacheable(sql) or not result.ok:
            return

        key = self._make_key(sql)
        payload = self._serialise_result(result)

        if self._memory is not None:
            await self._memory.set(key, payload, self._config.ttl_seconds)
        if self._redis is not None:
            await self._redis.set(key, payload, self._config.ttl_seconds)

        logger.debug("Cache SET key=%s rows=%d", key[:12], len(result.rows))

    async def invalidate(self, sql: str) -> None:
        """Explicitly evict the cached result for *sql*."""
        key = self._make_key(sql)
        if self._memory is not None:
            await self._memory.delete(key)
        if self._redis is not None:
            await self._redis.delete(key)

    async def clear_all(self) -> None:
        """Flush all caches."""
        if self._memory is not None:
            await self._memory.clear()
        if self._redis is not None:
            await self._redis.clear()

    def query_hit_counts(self) -> dict[str, int]:
        """Return {normalised_sql: hit_count} for all tracked queries."""
        return dict(self._hit_counter)

    def top_queries(self, n: int = 20) -> list[tuple[str, int]]:
        """Return the top-n most frequently cached/hit queries."""
        return self._hit_counter.most_common(n)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _make_key(self, sql: str) -> str:
        """Produce a stable cache key from normalised SQL."""
        normalised = _normalise_sql(sql)
        return "sg:" + hashlib.sha256(normalised.encode()).hexdigest()

    def _record_hit(self, sql: str) -> None:
        self._hit_counter[_normalise_sql(sql)] += 1

    @staticmethod
    def _serialise_result(result: QueryResult) -> dict:
        return {
            "columns": [(c.name, c.type_name, c.nullable) for c in result.columns],
            "rows": [list(r) for r in result.rows],
            "rowcount": result.rowcount,
        }

    @staticmethod
    def _deserialise_result(data: Any) -> QueryResult:
        from sql_gateway.backends.base import ColumnInfo
        if isinstance(data, QueryResult):
            return data
        cols = [ColumnInfo(name=c[0], type_name=c[1], nullable=c[2]) for c in data["columns"]]
        rows = [tuple(r) for r in data["rows"]]
        return QueryResult(columns=cols, rows=rows, rowcount=data.get("rowcount", len(rows)))


# ---------------------------------------------------------------------------
# SQL normalisation
# ---------------------------------------------------------------------------

_WHITESPACE_RE = re.compile(r"\s+")
_LITERAL_NUM_RE = re.compile(r"\b\d+\b")
_LITERAL_STR_RE = re.compile(r"'[^']*'")


def _normalise_sql(sql: str) -> str:
    """Strip literals and collapse whitespace for a query-shape key."""
    s = sql.strip().upper()
    s = _LITERAL_STR_RE.sub("?", s)
    s = _LITERAL_NUM_RE.sub("?", s)
    s = _WHITESPACE_RE.sub(" ", s)
    return s
