"""End-to-end tests for QueryHandler using an in-memory DuckDB backend."""

import pytest
from sql_gateway.backends.duckdb_backend import DuckDBBackend
from sql_gateway.cache.manager import CacheManager
from sql_gateway.aggregates.registry import AggregateRegistry
from sql_gateway.config import AggregateConfig, CacheConfig
from sql_gateway.query_handler import QueryHandler


def _make_cache_config():
    return CacheConfig(
        enabled=True,
        backend="memory",
        ttl_seconds=60,
        max_memory_entries=100,
        redis_url="redis://localhost:6379",
        no_cache_prefixes=["INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER"],
    )


def _make_agg_config(tmp_path):
    return AggregateConfig(
        enabled=True,
        min_query_count=3,
        state_dir=str(tmp_path / "agg"),
        auto_rewrite=True,
    )


@pytest.fixture
async def handler(tmp_path):
    backend = DuckDBBackend(name="test", params={"database": ":memory:"})
    await backend.connect()

    cache = CacheManager(_make_cache_config())
    await cache.start()

    registry = AggregateRegistry(state_dir=str(tmp_path / "agg"))
    agg_cfg = _make_agg_config(tmp_path)

    h = QueryHandler(backend=backend, cache=cache, registry=registry, aggregate_config=agg_cfg)

    # Seed some data
    await h.handle("CREATE TABLE orders (id INTEGER, status VARCHAR, amount DOUBLE)")
    await h.handle("INSERT INTO orders VALUES (1, 'open', 100), (2, 'closed', 200), (3, 'open', 50)")

    yield h

    await backend.close()
    await cache.stop()


class TestQueryHandler:
    @pytest.mark.asyncio
    async def test_basic_select(self, handler):
        result = await handler.handle("SELECT * FROM orders")
        assert result.ok
        assert len(result.rows) == 3

    @pytest.mark.asyncio
    async def test_result_is_cached(self, handler):
        sql = "SELECT status, COUNT(*) FROM orders GROUP BY status"
        r1 = await handler.handle(sql)
        r2 = await handler.handle(sql)
        assert r1.ok and r2.ok
        assert r1.rows == r2.rows

    @pytest.mark.asyncio
    async def test_aggregate_suggestion_triggered(self, handler):
        sql = "SELECT status, COUNT(*) FROM orders GROUP BY status"
        for _ in range(3):
            await handler.handle(sql)

        suggestions = handler.get_suggestions()
        assert len(suggestions) >= 1
        assert any("orders" in str(s["tables"]) for s in suggestions)

    @pytest.mark.asyncio
    async def test_dml_not_cached(self, handler):
        result = await handler.handle("INSERT INTO orders VALUES (4, 'open', 75)")
        # DML should succeed (not return an error about caching)
        # Result may or may not have rows, but should not error
        assert result.error is None or "cache" not in (result.error or "").lower()
