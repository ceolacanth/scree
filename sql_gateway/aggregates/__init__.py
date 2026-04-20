"""Aggregate detection, suggestion, and query rewriting."""

from sql_gateway.aggregates.registry import AggregateRegistry
from sql_gateway.aggregates.detector import AggregateDetector

__all__ = ["AggregateRegistry", "AggregateDetector"]
