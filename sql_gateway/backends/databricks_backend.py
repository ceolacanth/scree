"""
Databricks backend.

Executes SQL on a Databricks SQL Warehouse using the official
databricks-sql-connector.
"""

from __future__ import annotations

import logging
from typing import Any

from sql_gateway.backends.base import BackendBase, ColumnInfo, QueryResult

logger = logging.getLogger(__name__)

# Databricks type-code → SQL type name
_TYPE_MAP: dict[int, str] = {
    0: "VARCHAR",    # STRING
    1: "TINYINT",
    2: "SMALLINT",
    3: "INTEGER",
    4: "FLOAT",
    5: "DOUBLE",
    6: "BIGINT",
    7: "DATE",
    8: "TIMESTAMP",
    9: "DECIMAL",
    10: "BOOLEAN",
    11: "BINARY",
    12: "VARCHAR",
    13: "ARRAY",
    14: "MAP",
    15: "STRUCT",
}


class DatabricksBackend(BackendBase):
    """Backend that executes queries on a Databricks SQL Warehouse."""

    DIALECT = "databricks"

    def __init__(self, name: str, params: dict[str, Any]) -> None:
        super().__init__(name, params)
        # Required params:
        #   server_hostname  e.g. "adb-xxx.azuredatabricks.net"
        #   http_path        e.g. "/sql/1.0/warehouses/abc123"
        #   access_token     PAT or OAuth token
        # Optional:
        #   catalog, schema, timeout_seconds
        self._params = params
        self._conn: Any = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        try:
            from databricks import sql as dbsql  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "databricks-sql-connector is not installed. "
                "Run: pip install sql-gateway[databricks]"
            ) from exc

        required = ("server_hostname", "http_path", "access_token")
        for key in required:
            if key not in self._params:
                raise ValueError(f"DatabricksBackend requires param '{key}'")

        self._conn = dbsql.connect(
            server_hostname=self._params["server_hostname"],
            http_path=self._params["http_path"],
            access_token=self._params["access_token"],
            catalog=self._params.get("catalog"),
            schema=self._params.get("schema"),
        )
        logger.info(
            "Databricks backend '%s' connected (host=%s)",
            self.name,
            self._params["server_hostname"],
        )

    async def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
            logger.info("Databricks backend '%s' closed", self.name)

    # ------------------------------------------------------------------
    # Query execution
    # ------------------------------------------------------------------

    async def execute(self, sql: str) -> QueryResult:
        if self._conn is None:
            return QueryResult.from_error("Databricks backend not connected")

        try:
            with self._conn.cursor() as cursor:
                cursor.execute(sql)

                if cursor.description is None:
                    # DML / DDL — no result set
                    return QueryResult(rowcount=cursor.rowcount or 0)

                col_info = [
                    ColumnInfo(
                        name=desc[0],
                        type_name=_TYPE_MAP.get(desc[1], "VARCHAR"),
                        nullable=desc[6] != 0 if len(desc) > 6 else True,
                    )
                    for desc in cursor.description
                ]
                rows = [tuple(row) for row in cursor.fetchall()]
                return QueryResult(columns=col_info, rows=rows, rowcount=len(rows))

        except Exception as exc:
            logger.warning("Databricks execute error: %s", exc)
            return QueryResult.from_error(str(exc))

    # ------------------------------------------------------------------
    # Schema introspection
    # ------------------------------------------------------------------

    async def list_tables(self, schema: str | None = None) -> list[str]:
        clause = f"IN SCHEMA {schema}" if schema else ""
        result = await self.execute(f"SHOW TABLES {clause}")
        if not result.ok or not result.rows:
            return []
        # SHOW TABLES returns (database, tableName, isTemporary)
        return [row[1] for row in result.rows]

    async def get_table_schema(self, table: str, schema: str | None = None) -> list[ColumnInfo]:
        full_name = f"{schema}.{table}" if schema else table
        result = await self.execute(f"DESCRIBE TABLE {full_name}")
        if not result.ok:
            return []
        cols = []
        for row in result.rows:
            if row[0] and not row[0].startswith("#"):
                cols.append(ColumnInfo(name=row[0], type_name=(row[1] or "STRING").upper()))
        return cols
