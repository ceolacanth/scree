"""
Abstract base class for all sql-gateway backends.

Every backend (DuckDB, Databricks, plugin, …) must implement this interface.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any, Sequence


@dataclass
class ColumnInfo:
    """Metadata about a single result column."""
    name: str
    type_name: str = "VARCHAR"   # SQL type hint — used when building result sets
    nullable: bool = True


@dataclass
class QueryResult:
    """Container returned by every backend execute call."""
    columns: list[ColumnInfo] = field(default_factory=list)
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    rowcount: int = 0            # affected rows (for DML)
    error: str | None = None     # set when the query failed

    @classmethod
    def from_error(cls, msg: str) -> "QueryResult":
        return cls(error=msg)

    @property
    def ok(self) -> bool:
        return self.error is None


class BackendBase(abc.ABC):
    """Abstract backend that sql-gateway routes queries to."""

    # Subclasses set this to the sqlglot dialect name they speak
    DIALECT: str = "mysql"

    def __init__(self, name: str, params: dict[str, Any]) -> None:
        self.name = name
        self.params = params

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @abc.abstractmethod
    async def connect(self) -> None:
        """Establish connection / open the database."""

    @abc.abstractmethod
    async def close(self) -> None:
        """Release all resources."""

    # ------------------------------------------------------------------
    # Query execution
    # ------------------------------------------------------------------

    @abc.abstractmethod
    async def execute(self, sql: str) -> QueryResult:
        """Execute *sql* and return a QueryResult."""

    async def execute_many(self, statements: Sequence[str]) -> list[QueryResult]:
        """Execute multiple statements sequentially."""
        results = []
        for stmt in statements:
            results.append(await self.execute(stmt))
        return results

    # ------------------------------------------------------------------
    # Schema introspection (optional overrides)
    # ------------------------------------------------------------------

    async def list_tables(self, schema: str | None = None) -> list[str]:
        """Return table names in *schema* (or the default schema)."""
        return []

    async def get_table_schema(self, table: str, schema: str | None = None) -> list[ColumnInfo]:
        """Return column metadata for *table*."""
        return []

    # ------------------------------------------------------------------
    # Aggregate DDL execution (optional override)
    # ------------------------------------------------------------------

    async def create_aggregate(self, ddl_sql: str) -> QueryResult:
        """Create an aggregate table/view by running *ddl_sql*."""
        return await self.execute(ddl_sql)

    # ------------------------------------------------------------------
    # Dunder helpers
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return f"<{type(self).__name__} name={self.name!r}>"
