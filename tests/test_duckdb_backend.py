"""Integration tests for the DuckDB backend."""

import pytest
from sql_gateway.backends.duckdb_backend import DuckDBBackend


@pytest.fixture
async def backend():
    b = DuckDBBackend(name="test", params={"database": ":memory:"})
    await b.connect()
    yield b
    await b.close()


class TestDuckDBBackend:
    @pytest.mark.asyncio
    async def test_simple_select(self, backend):
        result = await backend.execute("SELECT 42 AS answer")
        assert result.ok
        assert len(result.rows) == 1
        assert result.rows[0][0] == 42

    @pytest.mark.asyncio
    async def test_create_and_query_table(self, backend):
        await backend.execute("CREATE TABLE test_t (id INTEGER, name VARCHAR)")
        await backend.execute("INSERT INTO test_t VALUES (1, 'Alice'), (2, 'Bob')")
        result = await backend.execute("SELECT * FROM test_t ORDER BY id")
        assert result.ok
        assert len(result.rows) == 2
        assert result.rows[0] == (1, "Alice")

    @pytest.mark.asyncio
    async def test_aggregate_query(self, backend):
        await backend.execute("CREATE TABLE sales (region VARCHAR, amount DOUBLE)")
        await backend.execute(
            "INSERT INTO sales VALUES ('East', 100), ('West', 200), ('East', 150)"
        )
        result = await backend.execute(
            "SELECT region, SUM(amount) AS total FROM sales GROUP BY region ORDER BY region"
        )
        assert result.ok
        assert len(result.rows) == 2
        regions = [row[0] for row in result.rows]
        assert "East" in regions
        assert "West" in regions

    @pytest.mark.asyncio
    async def test_invalid_sql_returns_error(self, backend):
        result = await backend.execute("SELECT FROM WHERE")
        assert not result.ok
        assert result.error is not None

    @pytest.mark.asyncio
    async def test_list_tables(self, backend):
        await backend.execute("CREATE TABLE visible_table (id INTEGER)")
        tables = await backend.list_tables()
        assert "visible_table" in tables
