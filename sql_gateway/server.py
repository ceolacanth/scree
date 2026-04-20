"""
MySQL-compatible server built on top of mysql-mimic.

mysql-mimic handles the wire protocol; we hook into it by implementing a
custom MysqlMimic subclass that delegates query execution to QueryHandler.

Clients connect with any standard MySQL driver:
    mysql -h 127.0.0.1 -P 3306 -u root
    conn = mysql.connector.connect(host="localhost", port=3306, user="root")
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator

from mysql_mimic import MysqlServer, Session  # type: ignore
from mysql_mimic.results import AllowedResult  # type: ignore

from sql_gateway.backends.base import BackendBase, QueryResult
from sql_gateway.cache.manager import CacheManager
from sql_gateway.aggregates.registry import AggregateRegistry
from sql_gateway.config import Config
from sql_gateway.query_handler import QueryHandler

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Custom mysql-mimic Session
# ---------------------------------------------------------------------------

class GatewaySession(Session):
    """One session per connected MySQL client."""

    def __init__(self, handler: QueryHandler, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._handler = handler

    async def query(self, expression: Any, sql: str, attrs: dict) -> AllowedResult:
        """Called by mysql-mimic for every statement the client sends."""
        logger.debug("Client SQL: %s", sql[:200])

        result: QueryResult = await self._handler.handle(sql)

        if not result.ok:
            # Raise a MySQL-compatible error
            raise Exception(result.error)

        if not result.columns:
            # DML / DDL — return affected rows
            return None  # mysql-mimic interprets None as OK packet

        # Build the column headers expected by mysql-mimic
        columns = [col.name for col in result.columns]
        rows = result.rows
        return rows, columns


# ---------------------------------------------------------------------------
# Server factory and runner
# ---------------------------------------------------------------------------

class GatewayServer:
    """Wraps MysqlServer and manages the backend / cache lifecycle."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._backend: BackendBase | None = None
        self._cache: CacheManager | None = None
        self._registry: AggregateRegistry | None = None
        self._handler: QueryHandler | None = None
        self._server: MysqlServer | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        from sql_gateway.backends.plugin_loader import load_backend

        cfg = self._config

        # 1. Backend
        if not cfg.backends:
            raise RuntimeError("No backends configured")

        backend_cfg = cfg.backends[0]   # use first backend as default
        self._backend = load_backend(backend_cfg)
        await self._backend.connect()

        # 2. Cache
        self._cache = CacheManager(cfg.cache)
        await self._cache.start()

        # 3. Aggregate registry
        self._registry = AggregateRegistry(state_dir=cfg.aggregates.state_dir)

        # 4. Query handler
        self._handler = QueryHandler(
            backend=self._backend,
            cache=self._cache,
            registry=self._registry,
            aggregate_config=cfg.aggregates,
        )

        # 5. MySQL server
        handler = self._handler   # capture for closure

        def session_factory(*args: Any, **kwargs: Any) -> GatewaySession:
            return GatewaySession(handler, *args, **kwargs)

        self._server = MysqlServer(session_factory=session_factory)

        logger.info(
            "Starting sql-gateway on %s:%d",
            cfg.server.host,
            cfg.server.port,
        )
        await self._server.start_server(
            host=cfg.server.host,
            port=cfg.server.port,
        )

    async def serve_forever(self) -> None:
        """Block until the server is stopped."""
        if self._server is None:
            raise RuntimeError("Server not started — call start() first")
        await self._server.serve_forever()

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
        if self._cache:
            await self._cache.stop()
        if self._backend:
            await self._backend.close()
        logger.info("sql-gateway stopped")

    # ------------------------------------------------------------------
    # Convenience: run from sync context
    # ------------------------------------------------------------------

    def run(self) -> None:
        """Run the server synchronously (blocking)."""
        asyncio.run(self._run_async())

    async def _run_async(self) -> None:
        await self.start()
        try:
            await self.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            await self.stop()
