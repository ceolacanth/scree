"""Tests for the cache layer."""

import pytest
from sql_gateway.backends.base import ColumnInfo, QueryResult
from sql_gateway.cache.manager import CacheManager, _normalise_sql
from sql_gateway.config import CacheConfig


def _make_result() -> QueryResult:
    return QueryResult(
        columns=[ColumnInfo(name="id"), ColumnInfo(name="name")],
        rows=[(1, "Alice"), (2, "Bob")],
        rowcount=2,
    )


def _memory_config(**kwargs) -> CacheConfig:
    defaults = dict(
        enabled=True,
        backend="memory",
        ttl_seconds=60,
        max_memory_entries=100,
        redis_url="redis://localhost:6379/0",
        no_cache_prefixes=["INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER"],
    )
    defaults.update(kwargs)
    return CacheConfig(**defaults)


class TestCacheManager:
    @pytest.mark.asyncio
    async def test_miss_returns_none(self):
        mgr = CacheManager(_memory_config())
        await mgr.start()
        result = await mgr.get("SELECT 1")
        assert result is None

    @pytest.mark.asyncio
    async def test_set_and_get(self):
        mgr = CacheManager(_memory_config())
        await mgr.start()

        sql = "SELECT * FROM orders WHERE status = 'open'"
        original = _make_result()
        await mgr.set(sql, original)

        cached = await mgr.get(sql)
        assert cached is not None
        assert len(cached.rows) == 2
        assert cached.rows[0] == (1, "Alice")

    @pytest.mark.asyncio
    async def test_non_select_not_cached(self):
        mgr = CacheManager(_memory_config())
        await mgr.start()

        sql = "INSERT INTO t VALUES (1)"
        assert mgr.is_cacheable(sql) is False

    @pytest.mark.asyncio
    async def test_clear(self):
        mgr = CacheManager(_memory_config())
        await mgr.start()

        sql = "SELECT 1"
        await mgr.set(sql, _make_result())
        await mgr.clear_all()
        assert await mgr.get(sql) is None

    @pytest.mark.asyncio
    async def test_cache_disabled(self):
        mgr = CacheManager(_memory_config(enabled=False))
        await mgr.start()
        assert mgr.is_cacheable("SELECT 1") is False


class TestNormalisation:
    def test_strips_string_literals(self):
        a = _normalise_sql("SELECT * FROM t WHERE name = 'Alice'")
        b = _normalise_sql("SELECT * FROM t WHERE name = 'Bob'")
        assert a == b

    def test_strips_numbers(self):
        a = _normalise_sql("SELECT * FROM t LIMIT 10")
        b = _normalise_sql("SELECT * FROM t LIMIT 99")
        assert a == b
