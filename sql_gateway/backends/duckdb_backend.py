"""
DuckDB backend.

Runs SQL directly in an in-process DuckDB database.  Great for local
development, testing, and lightweight analytical workloads.
"""

from __future__ import annotations

import logging
from typing import Any

from sql_gateway.backends.base import BackendBase, ColumnInfo, QueryResult

logger = logging.getLogger(__name__)


class DuckDBBackend(BackendBase):
    """Backend that executes queries on a local DuckDB database."""

    DIALECT = "duckdb"

    def __init__(self, name: str, params: dict[str, Any]) -> None:
        super().__init__(name, params)
        # params:
        #   database: path to .duckdb file, or ":memory:" (default)
        #   read_only: bool (default False)
        self._db_path: str = params.get("database", ":memory:")
        self._read_only: bool = params.get("read_only", False)
        self._conn: Any = None   # duckdb.DuckDBPyConnection

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        try:
            import duckdb  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "DuckDB is not installed. Run: pip install sql-gateway[duckdb]"
            ) from exc

        self._conn = duckdb.connect(
            database=self._db_path,
            read_only=self._read_only,
        )
        logger.info("DuckDB backend '%s' connected (db=%s)", self.name, self._db_path)

    async def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
            logger.info("DuckDB backend '%s' closed", self.name)

    # ------------------------------------------------------------------
    # Query execution
    # ------------------------------------------------------------------

    async def execute(self, sql: str) -> QueryResult:
        if self._conn is None:
            return QueryResult.from_error("DuckDB backend not connected")

        try:
            rel = self._conn.execute(sql)
            # DML statements (INSERT / UPDATE / DELETE / CREATE …)
            if rel is None or rel.description is None:
                return QueryResult(rowcount=rel.rowcount if rel else 0)

            col_info = [
                ColumnInfo(
                    name=desc[0],
                    type_name=_duckdb_type(desc[1]),
                )
                for desc in rel.description
            ]
            rows = [tuple(row) for row in rel.fetchall()]
            return QueryResult(columns=col_info, rows=rows, rowcount=len(rows))

        except Exception as exc:
            logger.warning("DuckDB execute error: %s", exc)
            return QueryResult.from_error(str(exc))

    # ------------------------------------------------------------------
    # Schema introspection
    # ------------------------------------------------------------------

    async def list_tables(self, schema: str | None = None) -> list[str]:
        schema_filter = f"table_schema = '{schema}'" if schema else "table_schema = 'main'"
        result = await self.execute(
            f"SELECT table_name FROM information_schema.tables WHERE {schema_filter}"
        )
        if not result.ok:
            return []
        return [row[0] for row in result.rows]

    async def get_table_schema(self, table: str, schema: str | None = None) -> list[ColumnInfo]:
        schema_name = schema or "main"
        result = await self.execute(
            f"SELECT column_name, data_type FROM information_schema.columns "
            f"WHERE table_schema = '{schema_name}' AND table_name = '{table}'"
        )
        if not result.ok:
            return []
        return [ColumnInfo(name=row[0], type_name=row[1]) for row in result.rows]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _duckdb_type(duckdb_type_code: Any) -> str:
    """Convert DuckDB type descriptor to a SQL type string."""
    # duckdb returns type objects or strings depending on version
    name = str(duckdb_type_code).upper()
    if "INT" in name:
        return "BIGINT"
    if "FLOAT" in name or "DOUBLE" in name or "DECIMAL" in name:
        return "DOUBLE"
    if "BOOL" in name:
        return "BOOLEAN"
    if "DATE" in name:
        return "DATE"
    if "TIME" in name:
        return "TIMESTAMP"
    return "VARCHAR"
