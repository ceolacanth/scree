"""
ExampleBackend — a minimal sql-gateway backend plugin that returns
hard-coded data.  Use this as a template for your own integrations.

To implement a real backend:
  1. Copy this file to your own package.
  2. Replace ExampleBackend.DIALECT with your database's sqlglot dialect.
  3. Implement connect(), close(), and execute().
  4. Optionally override list_tables() and get_table_schema().
"""

from __future__ import annotations

import logging
from typing import Any

from sql_gateway.backends.base import BackendBase, ColumnInfo, QueryResult

logger = logging.getLogger(__name__)


class ExampleBackend(BackendBase):
    """A stub backend that echoes queries back as result sets."""

    # Set this to the sqlglot dialect your database uses.
    # Valid values: "mysql", "duckdb", "databricks", "snowflake", "bigquery", …
    DIALECT = "mysql"

    def __init__(self, name: str, params: dict[str, Any]) -> None:
        super().__init__(name, params)
        self._greeting = params.get("greeting", "Hello")

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        logger.info("ExampleBackend '%s' connected (greeting=%s)", self.name, self._greeting)

    async def close(self) -> None:
        logger.info("ExampleBackend '%s' closed", self.name)

    # ------------------------------------------------------------------
    # Query execution
    # ------------------------------------------------------------------

    async def execute(self, sql: str) -> QueryResult:
        """Return a single-row result set echoing the SQL back."""
        columns = [
            ColumnInfo(name="backend", type_name="VARCHAR"),
            ColumnInfo(name="sql", type_name="VARCHAR"),
            ColumnInfo(name="greeting", type_name="VARCHAR"),
        ]
        rows = [(self.name, sql[:200], self._greeting)]
        return QueryResult(columns=columns, rows=rows, rowcount=1)

    # ------------------------------------------------------------------
    # Schema introspection
    # ------------------------------------------------------------------

    async def list_tables(self, schema: str | None = None) -> list[str]:
        return ["example_table"]

    async def get_table_schema(self, table: str, schema: str | None = None) -> list[ColumnInfo]:
        return [
            ColumnInfo(name="id", type_name="BIGINT"),
            ColumnInfo(name="name", type_name="VARCHAR"),
        ]
