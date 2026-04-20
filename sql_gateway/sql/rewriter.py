"""
Query rewriter.

Rewrites SELECT queries to use pre-built aggregate tables/views when possible,
reducing query latency and load on the target backend.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import sqlglot
import sqlglot.expressions as exp

logger = logging.getLogger(__name__)


@dataclass
class AggregateMatch:
    """Describes how a query can use an existing aggregate."""
    aggregate_name: str          # name of the aggregate table/view
    rewritten_sql: str           # the rewritten query targeting the aggregate
    original_sql: str


class QueryRewriter:
    """Rewrites queries to use aggregate tables registered in an AggregateRegistry."""

    def __init__(self, registry: "AggregateRegistry") -> None:  # noqa: F821
        self._registry = registry

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def rewrite(self, sql: str, dialect: str = "mysql") -> AggregateMatch | None:
        """Attempt to rewrite *sql* using a known aggregate.

        Returns an AggregateMatch when a rewrite is possible, or None.
        """
        try:
            stmts = sqlglot.parse(sql, read=dialect)
        except Exception:
            return None

        if not stmts or not isinstance(stmts[0], (exp.Select, exp.With)):
            return None

        query = stmts[0]
        if isinstance(query, exp.With):
            # For CTEs, grab the final SELECT for analysis
            query = query.find(exp.Select)
            if query is None:
                return None

        query_info = self._extract_query_info(stmts[0])
        if query_info is None:
            return None

        match = self._find_matching_aggregate(query_info)
        if match is None:
            return None

        rewritten = self._build_rewritten_sql(stmts[0], query_info, match)
        if rewritten is None:
            return None

        return AggregateMatch(
            aggregate_name=match["name"],
            rewritten_sql=rewritten,
            original_sql=sql,
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _extract_query_info(self, stmt: exp.Expression) -> dict | None:
        """Extract table, GROUP BY columns, and aggregate functions."""
        select = stmt.find(exp.Select)
        if select is None:
            return None

        # Tables referenced
        tables = {t.name for t in stmt.find_all(exp.Table)}

        # GROUP BY columns
        group = select.find(exp.Group)
        group_cols: list[str] = []
        if group:
            for col in group.find_all(exp.Column):
                group_cols.append(col.name)

        # Aggregate functions used
        agg_funcs = [
            type(f).__name__.upper()
            for f in select.find_all(exp.AggFunc)
        ]

        return {
            "tables": tables,
            "group_cols": group_cols,
            "agg_funcs": agg_funcs,
        }

    def _find_matching_aggregate(self, query_info: dict) -> dict | None:
        """Look for a registered aggregate that satisfies this query."""
        for agg in self._registry.list_aggregates():
            if not agg.get("active"):
                continue
            # The aggregate must cover the same base tables
            if not agg["tables"].issubset(query_info["tables"]):
                continue
            # The aggregate must be grouped on at least the query's group cols
            agg_group_cols = set(agg.get("group_cols", []))
            if not set(query_info["group_cols"]).issubset(agg_group_cols):
                continue
            # The aggregate must provide all required agg functions
            agg_funcs = set(agg.get("agg_funcs", []))
            if not set(query_info["agg_funcs"]).issubset(agg_funcs):
                continue
            return agg
        return None

    def _build_rewritten_sql(
        self,
        original_stmt: exp.Expression,
        query_info: dict,
        aggregate: dict,
    ) -> str | None:
        """Replace table references with the aggregate table name."""
        try:
            cloned = original_stmt.copy()
            agg_name = aggregate["name"]
            # Replace all FROM / JOIN table references that are base tables of the aggregate
            for table in cloned.find_all(exp.Table):
                if table.name in aggregate["tables"]:
                    table.set("this", exp.to_identifier(agg_name))
            # Remove GROUP BY (aggregate already has it pre-computed)
            select = cloned.find(exp.Select)
            if select and len(aggregate["tables"]) == 1:
                group = select.find(exp.Group)
                if group:
                    group.pop()
            return cloned.sql(dialect="mysql")
        except Exception as exc:
            logger.warning("Rewrite failed: %s", exc)
            return None
