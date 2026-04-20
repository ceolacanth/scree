"""
Plugin loader for dynamically registering custom backends.

A plugin backend is any Python class that:
  1. Lives in an importable module.
  2. Subclasses BackendBase (or at least implements its interface).
  3. Is referenced in the config as plugin_class: "mypackage.mymodule.MyBackend".

Example config snippet:

    backends:
      - type: plugin
        name: my_custom_db
        plugin_class: mycompany.gateways.MyDatabase
        params:
          host: db.internal
          port: 9000
"""

from __future__ import annotations

import importlib
import logging
from typing import Any

from sql_gateway.backends.base import BackendBase
from sql_gateway.config import BackendConfig

logger = logging.getLogger(__name__)

# Built-in backend type -> class path
_BUILTIN_BACKENDS: dict[str, str] = {
    "duckdb": "sql_gateway.backends.duckdb_backend.DuckDBBackend",
    "databricks": "sql_gateway.backends.databricks_backend.DatabricksBackend",
}


def load_backend(config: BackendConfig) -> BackendBase:
    """Instantiate and return a backend from a BackendConfig.

    Built-in types are resolved automatically; plugin types require a
    *plugin_class* field in the config.
    """
    class_path = _resolve_class_path(config)
    cls = _import_class(class_path)

    if not issubclass(cls, BackendBase):
        raise TypeError(
            f"Plugin class '{class_path}' must subclass BackendBase"
        )

    backend: BackendBase = cls(name=config.name, params=config.params)
    logger.info("Loaded backend '%s' -> %s", config.name, class_path)
    return backend


def _resolve_class_path(config: BackendConfig) -> str:
    if config.type == "plugin":
        if not config.plugin_class:
            raise ValueError(
                "Backend type 'plugin' requires a 'plugin_class' field in config"
            )
        return config.plugin_class

    if config.type in _BUILTIN_BACKENDS:
        return _BUILTIN_BACKENDS[config.type]

    raise ValueError(
        f"Unknown backend type '{config.type}'. "
        f"Built-in types: {list(_BUILTIN_BACKENDS)}. "
        f"For custom backends, use type: plugin and set plugin_class."
    )


def _import_class(class_path: str) -> type:
    """Import a class from a dotted module path like 'pkg.module.ClassName'."""
    try:
        module_path, class_name = class_path.rsplit(".", 1)
        module = importlib.import_module(module_path)
        return getattr(module, class_name)
    except (ImportError, AttributeError, ValueError) as exc:
        raise ImportError(f"Cannot import backend class '{class_path}': {exc}") from exc
