"""
Configuration loading and validation.

Reads a YAML config file and exposes a typed Config dataclass.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


# ---------------------------------------------------------------------------
# Sub-configs
# ---------------------------------------------------------------------------

@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 3306
    max_connections: int = 100


@dataclass
class BackendConfig:
    """Config for one registered backend."""
    type: str                          # e.g. "duckdb", "databricks", "plugin"
    name: str = "default"             # logical name used in routing
    params: dict[str, Any] = field(default_factory=dict)
    # Optional plugin fully-qualified class path, e.g. "mypackage.MyBackend"
    plugin_class: str | None = None


@dataclass
class CacheConfig:
    enabled: bool = True
    backend: str = "memory"           # "memory" | "redis" | "both"
    ttl_seconds: int = 300
    max_memory_entries: int = 1000
    redis_url: str = "redis://localhost:6379/0"
    # Queries that match these prefixes are never cached
    no_cache_prefixes: list[str] = field(default_factory=lambda: ["INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER"])


@dataclass
class AggregateConfig:
    enabled: bool = True
    # Minimum times a query pattern must be seen before suggesting an aggregate
    min_query_count: int = 5
    # Directory where aggregate DDL files are persisted
    state_dir: str = "./aggregate_state"
    # Automatically rewrite queries to use known aggregates
    auto_rewrite: bool = True


@dataclass
class Config:
    server: ServerConfig = field(default_factory=ServerConfig)
    backends: list[BackendConfig] = field(default_factory=list)
    default_backend: str = "default"
    cache: CacheConfig = field(default_factory=CacheConfig)
    aggregates: AggregateConfig = field(default_factory=AggregateConfig)
    log_level: str = "INFO"


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

def load_config(path: str | Path | None = None) -> Config:
    """Load configuration from a YAML file.

    Falls back to environment variables and sensible defaults when no file is
    provided.
    """
    raw: dict[str, Any] = {}

    if path is not None:
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"Config file not found: {p}")
        with p.open() as fh:
            raw = yaml.safe_load(fh) or {}

    # ---- server ----
    srv_raw = raw.get("server", {})
    server = ServerConfig(
        host=srv_raw.get("host", os.environ.get("GATEWAY_HOST", "0.0.0.0")),
        port=int(srv_raw.get("port", os.environ.get("GATEWAY_PORT", 3306))),
        max_connections=int(srv_raw.get("max_connections", 100)),
    )

    # ---- backends ----
    backends: list[BackendConfig] = []
    for b in raw.get("backends", []):
        backends.append(BackendConfig(
            type=b["type"],
            name=b.get("name", "default"),
            params=b.get("params", {}),
            plugin_class=b.get("plugin_class"),
        ))

    # ---- cache ----
    c_raw = raw.get("cache", {})
    cache = CacheConfig(
        enabled=c_raw.get("enabled", True),
        backend=c_raw.get("backend", "memory"),
        ttl_seconds=int(c_raw.get("ttl_seconds", 300)),
        max_memory_entries=int(c_raw.get("max_memory_entries", 1000)),
        redis_url=c_raw.get("redis_url", os.environ.get("REDIS_URL", "redis://localhost:6379/0")),
        no_cache_prefixes=c_raw.get("no_cache_prefixes",
                                    ["INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER"]),
    )

    # ---- aggregates ----
    a_raw = raw.get("aggregates", {})
    aggregates = AggregateConfig(
        enabled=a_raw.get("enabled", True),
        min_query_count=int(a_raw.get("min_query_count", 5)),
        state_dir=a_raw.get("state_dir", "./aggregate_state"),
        auto_rewrite=a_raw.get("auto_rewrite", True),
    )

    return Config(
        server=server,
        backends=backends,
        default_backend=raw.get("default_backend", "default"),
        cache=cache,
        aggregates=aggregates,
        log_level=raw.get("log_level", "INFO"),
    )
