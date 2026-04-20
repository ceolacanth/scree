"""
AggregateDetector — analyses query patterns and suggests aggregate tables.

Algorithm
---------
1.  Every incoming SELECT is parsed; we extract:
      - base table(s) referenced
      - GROUP BY columns
      - aggregate functions used (SUM / COUNT / AVG / MIN / MAX)
      - projected columns (SELECT list)

2.  Queries are *fingerprinted* by (tables, group_cols, agg_funcs) ignoring
    literal values.

3.  When a fingerprint is seen >= min_query_count times, the detector
    generates:
      a. A suggested aggregate table name.
      b. CREATE TABLE … AS SELECT … DDL that pre-computes the aggregate.
      c. An AggregateEntry that is registered in the AggregateRegistry.

4.  The DDL is returned as a suggestion — the caller decides whether to
    actually run it on the backend.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import sqlglot
import sqlglot.expressions as exp

from sql_gateway.aggregates.registry import AggregateEntry, AggregateRegistry

logger = logging.getLogger(__name__)


@dataclass
class AggregateSuggestion:
    """Returned when the detector decides an aggregate should be created."""
    name: str
    ddl: str                         # CREATE TABLE … AS SELECT … SQL
    tables: set[str]
    group_cols: list[str]
    agg_funcs: list[str]
    query_count: int                 # how many times this pattern was seen


class AggregateDetector:
    """Watches query patterns and suggests materialized aggregates."""

    def __init__(
        self,
        registry: AggregateRegistry,
        min_query_count: int = 5,
        dialect: str = "mysql",
    ) -> None:
        self._registry = registry
        self._min_query_count = min_query_count
        self._dialect = dialect
        # fingerprint -> count
        self._pattern_counts: Counter[str] = Counter()
        # fingerprint -> extracted info (cached from first parse)
        self._pattern_info: dict[str, dict] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def observe(self, sql: str) -> AggregateSuggestion | None:
        """Record a query and return a suggestion if a threshold is reached.

        Returns None if no suggestion is ready yet.
        """
        info = self._extract_query_info(sql)
        if info is None:
            return None

        fingerprint = _make_fingerprint(info)
        self._pattern_counts[fingerprint] += 1
        if fingerprint not in self._pattern_info:
            self._pattern_info[fingerprint] = info

        count = self._pattern_counts[fingerprint]

        # Check if we already have an aggregate for this pattern
        existing_name = _agg_name_for_fingerprint(fingerprint)
        if self._registry.get(existing_name) is not None:
            return None   # already suggested / built

        if count >= self._min_query_count:
            return self._build_suggestion(fingerprint, info, count)

        return None

    def observe_and_register(self, sql: str) -> AggregateSuggestion | None:
        """Like observe() but also registers the suggestion in the registry."""
        suggestion = self.observe(sql)
        if suggestion is None:
            return None

        entry = AggregateEntry(
            name=suggestion.name,
            tables=suggestion.tables,
            group_cols=suggestion.group_cols,
            agg_funcs=suggestion.agg_funcs,
            ddl=suggestion.ddl,
            active=False,
        )
        self._registry.add(entry)
        logger.info(
            "AggregateDetector: new suggestion '%s' after %d observations",
            suggestion.name,
            suggestion.query_count,
        )
        return suggestion

    def get_ddl_for_pattern(self, sql: str) -> str | None:
        """Return the DDL for the aggregate that matches this query, or None."""
        info = self._extract_query_info(sql)
        if not info:
            return None
        fingerprint = _make_fingerprint(info)
        name = _agg_name_for_fingerprint(fingerprint)
        entry = self._registry.get(name)
        return entry.ddl if entry else None

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _extract_query_info(self, sql: str) -> dict | None:
        """Parse *sql* and return a dict with tables, group_cols, agg_funcs, cols."""
        try:
            stmts = sqlglot.parse(sql, read=self._dialect, error_level=sqlglot.ErrorLevel.WARN)
        except Exception:
            return None

        if not stmts:
            return None

        stmt = stmts[0]
        if not isinstance(stmt, (exp.Select, exp.With)):
            return None

        select = stmt.find(exp.Select)
        if select is None:
            return None

        # Tables
        tables = sorted({t.name for t in stmt.find_all(exp.Table) if t.name})

        # GROUP BY columns
        group = select.find(exp.Group)
        group_cols: list[str] = []
        if group:
            for col in group.find_all(exp.Column):
                group_cols.append(col.name)

        # Aggregate functions
        agg_types = sorted({
            type(f).__name__.upper()
            for f in select.find_all(exp.AggFunc)
        })

        if not tables or (not group_cols and not agg_types):
            return None  # Not a meaningful aggregate query

        # Projected columns (for building the CREATE TABLE)
        proj_cols = _extract_projection(select)

        return {
            "tables": tables,
            "group_cols": group_cols,
            "agg_funcs": agg_types,
            "proj_cols": proj_cols,
            "original_sql": sql,
        }

    def _build_suggestion(
        self, fingerprint: str, info: dict, count: int
    ) -> AggregateSuggestion:
        name = _agg_name_for_fingerprint(fingerprint)
        ddl = self._generate_ddl(name, info)
        return AggregateSuggestion(
            name=name,
            ddl=ddl,
            tables=set(info["tables"]),
            group_cols=info["group_cols"],
            agg_funcs=info["agg_funcs"],
            query_count=count,
        )

    @staticmethod
    def _generate_ddl(name: str, info: dict) -> str:
        """Generate CREATE TABLE … AS SELECT … DDL for the aggregate."""
        tables = info["tables"]
        group_cols = info["group_cols"]
        agg_funcs = info["agg_funcs"]

        # Build SELECT projection
        select_parts: list[str] = list(group_cols)
        for func in agg_funcs:
            if func == "COUNT":
                select_parts.append("COUNT(*) AS agg_count")
            elif func in ("SUM", "AVG", "MIN", "MAX"):
                # Generic placeholder — real column names come from the query
                select_parts.append(f"{func}(1) AS agg_{func.lower()}")

        select_clause = ", ".join(select_parts) if select_parts else "*"
        from_clause = ", ".join(tables)
        group_clause = (
            f" GROUP BY {', '.join(group_cols)}" if group_cols else ""
        )

        ddl = (
            f"CREATE TABLE {name} AS\n"
            f"SELECT {select_clause}\n"
            f"FROM {from_clause}{group_clause};\n"
        )
        return ddl


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_fingerprint(info: dict) -> str:
    """Stable hash of (tables, group_cols, agg_funcs)."""
    parts = (
        "|".join(sorted(info["tables"])),
        "|".join(sorted(info["group_cols"])),
        "|".join(sorted(info["agg_funcs"])),
    )
    raw = "::".join(parts)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _agg_name_for_fingerprint(fingerprint: str) -> str:
    return f"agg__{fingerprint}"


def _extract_projection(select: exp.Select) -> list[str]:
    """Return the list of projected column expressions as strings."""
    cols = []
    for expr in select.expressions:
        cols.append(expr.sql())
    return cols
