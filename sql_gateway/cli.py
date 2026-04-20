"""
Command-line interface for sql-gateway.

Usage
-----
    # Start the server with default in-memory DuckDB backend
    sql-gateway serve

    # Start with a config file
    sql-gateway serve --config gateway.yaml

    # List aggregate suggestions
    sql-gateway aggregates list --config gateway.yaml

    # Build a suggested aggregate on the backend
    sql-gateway aggregates build <name> --config gateway.yaml

    # Show cache stats
    sql-gateway cache stats --config gateway.yaml
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Optional

import click

from sql_gateway.config import BackendConfig, Config, load_config


# ---------------------------------------------------------------------------
# Root group
# ---------------------------------------------------------------------------

@click.group()
@click.version_option(package_name="sql-gateway")
def main() -> None:
    """sql-gateway — MySQL-compatible proxy for analytical backends."""


# ---------------------------------------------------------------------------
# serve
# ---------------------------------------------------------------------------

@main.command()
@click.option("--config", "-c", "config_path", default=None, help="Path to YAML config file")
@click.option("--host", default=None, help="Listen host (overrides config)")
@click.option("--port", default=None, type=int, help="Listen port (overrides config)")
@click.option("--backend", default=None,
              type=click.Choice(["duckdb", "databricks"], case_sensitive=False),
              help="Backend type (for quick start without a config file)")
@click.option("--db-path", default=":memory:", help="DuckDB database path (for duckdb backend)")
@click.option("--log-level", default="INFO",
              type=click.Choice(["DEBUG", "INFO", "WARNING", "ERROR"]),
              help="Logging level")
def serve(
    config_path: str | None,
    host: str | None,
    port: int | None,
    backend: str | None,
    db_path: str,
    log_level: str,
) -> None:
    """Start the sql-gateway MySQL-compatible server."""
    logging.basicConfig(
        level=getattr(logging, log_level),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    )

    config = _load_or_default(config_path)

    # CLI overrides
    if host:
        config.server.host = host
    if port:
        config.server.port = port
    if backend and not config.backends:
        config.backends = [BackendConfig(type=backend, name="default",
                                          params={"database": db_path})]

    if not config.backends:
        # Sensible default: in-memory DuckDB
        config.backends = [BackendConfig(type="duckdb", name="default",
                                          params={"database": ":memory:"})]
        click.echo("No backend configured — using in-memory DuckDB", err=True)

    from sql_gateway.server import GatewayServer
    server = GatewayServer(config)
    click.echo(
        f"sql-gateway listening on {config.server.host}:{config.server.port}  "
        f"(backend: {config.backends[0].type})"
    )
    server.run()


# ---------------------------------------------------------------------------
# aggregates sub-group
# ---------------------------------------------------------------------------

@main.group()
def aggregates() -> None:
    """Manage query aggregate suggestions."""


@aggregates.command("list")
@click.option("--config", "-c", "config_path", default=None)
@click.option("--all", "show_all", is_flag=True, help="Include already-active aggregates")
def aggregates_list(config_path: str | None, show_all: bool) -> None:
    """List aggregate suggestions."""
    config = _load_or_default(config_path)
    from sql_gateway.aggregates.registry import AggregateRegistry
    registry = AggregateRegistry(state_dir=config.aggregates.state_dir)

    entries = registry.list_active() + registry.list_suggestions() if show_all \
        else registry.list_suggestions()

    if not entries:
        click.echo("No aggregate suggestions yet.")
        return

    for entry in entries:
        status = "ACTIVE" if entry.active else "PENDING"
        click.echo(f"\n[{status}] {entry.name}")
        click.echo(f"  Tables:     {', '.join(sorted(entry.tables))}")
        click.echo(f"  Group by:   {', '.join(entry.group_cols)}")
        click.echo(f"  Functions:  {', '.join(entry.agg_funcs)}")
        click.echo(f"  Reuse hits: {entry.hit_count}")
        click.echo("  DDL:")
        for line in entry.ddl.splitlines():
            click.echo(f"    {line}")


@aggregates.command("build")
@click.argument("name")
@click.option("--config", "-c", "config_path", default=None)
def aggregates_build(name: str, config_path: str | None) -> None:
    """Build a pending aggregate on the backend."""
    config = _load_or_default(config_path)

    async def _run() -> None:
        from sql_gateway.aggregates.registry import AggregateRegistry
        from sql_gateway.backends.plugin_loader import load_backend
        from sql_gateway.cache.manager import CacheManager
        from sql_gateway.query_handler import QueryHandler

        backend = load_backend(config.backends[0])
        await backend.connect()
        cache = CacheManager(config.cache)
        await cache.start()
        registry = AggregateRegistry(state_dir=config.aggregates.state_dir)

        handler = QueryHandler(
            backend=backend,
            cache=cache,
            registry=registry,
            aggregate_config=config.aggregates,
        )
        result = await handler.build_aggregate(name)
        await backend.close()
        await cache.stop()

        if result.ok:
            click.echo(f"✓ Aggregate '{name}' built successfully.")
        else:
            click.echo(f"✗ Failed: {result.error}", err=True)
            sys.exit(1)

    asyncio.run(_run())


@aggregates.command("ddl")
@click.argument("name")
@click.option("--config", "-c", "config_path", default=None)
def aggregates_ddl(name: str, config_path: str | None) -> None:
    """Print the DDL for a specific aggregate."""
    config = _load_or_default(config_path)
    from sql_gateway.aggregates.registry import AggregateRegistry
    registry = AggregateRegistry(state_dir=config.aggregates.state_dir)
    entry = registry.get(name)
    if entry is None:
        click.echo(f"Aggregate '{name}' not found.", err=True)
        sys.exit(1)
    click.echo(entry.ddl)


# ---------------------------------------------------------------------------
# cache sub-group
# ---------------------------------------------------------------------------

@main.group()
def cache() -> None:
    """Manage the result cache."""


@cache.command("clear")
@click.option("--config", "-c", "config_path", default=None)
def cache_clear(config_path: str | None) -> None:
    """Flush all cached results."""
    config = _load_or_default(config_path)

    async def _run() -> None:
        from sql_gateway.cache.manager import CacheManager
        mgr = CacheManager(config.cache)
        await mgr.start()
        await mgr.clear_all()
        await mgr.stop()
        click.echo("Cache cleared.")

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_or_default(path: str | None) -> Config:
    if path:
        return load_config(path)
    # Try common locations
    for candidate in ("gateway.yaml", "config.yaml", "sql_gateway.yaml"):
        if Path(candidate).exists():
            return load_config(candidate)
    return load_config()
