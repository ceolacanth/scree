"""
QueryHandler — the central query processing pipeline.

For every incoming SQL statement from a MySQL client:

  1.  Classify the statement (SELECT, DML, DDL, SHOW, USE, …)
  2.  Check the result cache (SELECT only)
  3.  Translate the SQL to the target backend dialect
  4.  Optionally rewrite to use a pre-built aggregate
  5.  Execute on the backend
  6.  Store the result in cache
  7.  Feed the query to the aggregate detector
  8.  Return the QueryResult to the caller (mysql-mimic session)
"""

from __future__ import annotations

import logging
from typing import Any

from sql_gateway.aggregates.detector import AggregateDetector, AggregateSuggestion
from sql_gateway.aggregates.registry import AggregateRegistry
from sql_gateway.backends.base import BackendBase, QueryResult
from sql_gateway.cache.manager import CacheManager
from sql_gateway.config import AggregateConfig
from sql_gateway.sql.rewriter import QueryRewriter
from sql_gateway.sql.translator import SQLTranslator, TranslationError

logger = logging.getLogger(__name__)


class QueryHandler:
    """Orchestrates the full query lifecycle."""

    def __init__(
        self,
        backend: BackendBase,
        cache: CacheManager,
        registry: AggregateRegistry,
        aggregate_config: AggregateConfig,
    ) -> None:
        self._backend = backend
        self._cache = cache
        self._registry = registry
        self._agg_config = aggregate_config

        self._translator = SQLTranslator(backend.DIALECT)
        self._detector = AggregateDetector(
            registry=registry,
            min_query_count=aggregate_config.min_query_count,
        )
        self._rewriter = QueryRewriter(registry=registry)

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    async def handle(self, sql: str) -> QueryResult:
        """Process a single SQL statement end-to-end."""
        stmt_type = self._translator.get_statement_type(sql)

        logger.debug("handle: type=%s sql=%.80s", stmt_type, sql)

        # ── Non-SELECT statements (DML / DDL) ──────────────────────────
        if stmt_type not in ("SELECT", "WITH", "SHOW", "DESCRIBE", "EXPLAIN"):
            return await self._execute_dml(sql)

        # ── SELECT pipeline ────────────────────────────────────────────

        # 1. Feed aggregate detector FIRST (before cache) so frequency is
        #    tracked regardless of whether the result is cached.
        if self._agg_config.enabled:
            self._observe_query(sql)

        # 2. Cache lookup
        cached = await self._cache.get(sql)
        if cached is not None:
            logger.debug("Returning cached result")
            return cached

        # 2. Aggregate rewrite (if enabled)
        rewritten_sql = sql
        if self._agg_config.auto_rewrite and self._agg_config.enabled:
            match = self._rewriter.rewrite(sql)
            if match:
                logger.info(
                    "Query rewritten to use aggregate '%s'", match.aggregate_name
                )
                self._registry.record_hit(match.aggregate_name)
                rewritten_sql = match.rewritten_sql

        # 3. Translate to backend dialect
        try:
            translated = self._translator.translate(rewritten_sql)
        except TranslationError as exc:
            logger.warning("Translation error: %s", exc)
            return QueryResult.from_error(str(exc))

        # 4. Execute
        result = await self._backend.execute(translated)

        # 5. Cache result
        if result.ok:
            await self._cache.set(sql, result)

        return result

    # ------------------------------------------------------------------
    # Aggregate management helpers (called by the CLI / admin API)
    # ------------------------------------------------------------------

    async def build_aggregate(self, name: str) -> QueryResult:
        """Build an aggregate that has been suggested but not yet created."""
        entry = self._registry.get(name)
        if entry is None:
            return QueryResult.from_error(f"Aggregate '{name}' not found in registry")
        if entry.active:
            return QueryResult.from_error(f"Aggregate '{name}' is already active")

        # Translate DDL to backend dialect
        try:
            ddl = self._translator.translate(entry.ddl)
        except TranslationError as exc:
            return QueryResult.from_error(f"DDL translation failed: {exc}")

        result = await self._backend.create_aggregate(ddl)
        if result.ok:
            self._registry.mark_active(name)
            logger.info("Built aggregate '%s'", name)
        return result

    def get_suggestions(self) -> list[dict]:
        """Return all pending aggregate suggestions."""
        return [
            {
                "name": e.name,
                "tables": list(e.tables),
                "group_cols": e.group_cols,
                "agg_funcs": e.agg_funcs,
                "ddl": e.ddl,
                "hit_count": e.hit_count,
            }
            for e in self._registry.list_suggestions()
        ]

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    async def _execute_dml(self, sql: str) -> QueryResult:
        try:
            translated = self._translator.translate(sql)
        except TranslationError as exc:
            return QueryResult.from_error(str(exc))
        return await self._backend.execute(translated)

    def _observe_query(self, sql: str) -> None:
        try:
            suggestion = self._detector.observe_and_register(sql)
            if suggestion:
                logger.info(
                    "NEW AGGREGATE SUGGESTION: '%s'\n%s",
                    suggestion.name,
                    suggestion.ddl,
                )
        except Exception as exc:
            logger.debug("Detector error (non-fatal): %s", exc)
