"""Backend connectors for sql-gateway."""

from sql_gateway.backends.base import BackendBase, QueryResult
from sql_gateway.backends.plugin_loader import load_backend

__all__ = ["BackendBase", "QueryResult", "load_backend"]
