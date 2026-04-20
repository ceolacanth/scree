"""
SQL dialect translator.

Accepts MySQL SQL from clients and transpiles it to the target backend's
dialect using sqlglot.
"""

from __future__ import annotations

import logging
from typing import Literal

import sqlglot
import sqlglot.expressions as exp

logger = logging.getLogger(__name__)

# Mapping from our backend type names to sqlglot dialect names
DIALECT_MAP: dict[str, str] = {
    "duckdb": "duckdb",
    "databricks": "databricks",
    "snowflake": "snowflake",
    "bigquery": "bigquery",
    "spark": "spark",
    "trino": "trino",
    "presto": "presto",
    "mysql": "mysql",       # passthrough (no-op translation)
}


class TranslationError(Exception):
    """Raised when SQL cannot be translated."""


class SQLTranslator:
    """Translates SQL from MySQL dialect to a target backend dialect."""

    def __init__(self, target_dialect: str) -> None:
        if target_dialect not in DIALECT_MAP:
            raise ValueError(
                f"Unknown dialect '{target_dialect}'. "
                f"Supported: {list(DIALECT_MAP)}"
            )
        self.target_dialect = DIALECT_MAP[target_dialect]
        self._source_dialect = "mysql"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def translate(self, sql: str) -> str:
        """Translate *sql* from MySQL to the target dialect.

        Returns the translated SQL string.  Raises TranslationError on
        failure.
        """
        try:
            translated = sqlglot.transpile(
                sql,
                read=self._source_dialect,
                write=self.target_dialect,
                pretty=False,
                error_level=sqlglot.ErrorLevel.RAISE,
            )
            if not translated:
                raise TranslationError("Translation produced empty result")
            result = ";\n".join(translated)
            logger.debug("Translated SQL: %s -> %s", sql[:80], result[:80])
            return result
        except sqlglot.errors.SqlglotError as exc:
            raise TranslationError(f"Translation failed: {exc}") from exc

    def parse(self, sql: str) -> list[exp.Expression]:
        """Parse *sql* and return sqlglot AST nodes."""
        try:
            return sqlglot.parse(sql, read=self._source_dialect, error_level=sqlglot.ErrorLevel.RAISE)
        except sqlglot.errors.SqlglotError as exc:
            raise TranslationError(f"Parse failed: {exc}") from exc

    def is_read_only(self, sql: str) -> bool:
        """Return True if *sql* is a read-only statement (SELECT / SHOW / DESCRIBE)."""
        try:
            stmts = self.parse(sql)
            return all(
                isinstance(s, (exp.Select, exp.Show, exp.Describe, exp.With))
                for s in stmts
                if s is not None
            )
        except TranslationError:
            return False

    def get_statement_type(self, sql: str) -> str:
        """Return the statement type keyword (SELECT, INSERT, …) or UNKNOWN."""
        stripped = sql.strip().upper()
        for keyword in ("SELECT", "WITH", "INSERT", "UPDATE", "DELETE",
                        "CREATE", "DROP", "ALTER", "SHOW", "DESCRIBE",
                        "EXPLAIN", "SET", "USE"):
            if stripped.startswith(keyword):
                return keyword
        return "UNKNOWN"
