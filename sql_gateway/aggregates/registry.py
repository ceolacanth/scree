"""
AggregateRegistry — persists information about known aggregate tables/views.

Each aggregate entry tracks:
  - name:       the aggregate table/view name (e.g. "agg__orders__day__status")
  - tables:     set of base table names it covers
  - group_cols: columns used in GROUP BY
  - agg_funcs:  aggregate functions it precomputes (SUM, COUNT, AVG, …)
  - ddl:        the CREATE TABLE / CREATE VIEW SQL that creates it
  - active:     whether the aggregate has been built on the backend
  - hit_count:  how often it has been used for query rewriting

The registry is serialised to a JSON file on disk so it survives restarts.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class AggregateEntry:
    name: str
    tables: set[str]
    group_cols: list[str]
    agg_funcs: list[str]
    ddl: str
    active: bool = False
    hit_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["tables"] = list(self.tables)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "AggregateEntry":
        d["tables"] = set(d.get("tables", []))
        return cls(**d)


class AggregateRegistry:
    """Manages the set of known aggregate tables/views."""

    def __init__(self, state_dir: str = "./aggregate_state") -> None:
        self._state_dir = Path(state_dir)
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._path = self._state_dir / "aggregates.json"
        self._aggregates: dict[str, AggregateEntry] = {}
        self._load()

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def add(self, entry: AggregateEntry) -> None:
        """Register a new aggregate (or update an existing one)."""
        self._aggregates[entry.name] = entry
        self._save()
        logger.info("AggregateRegistry: added '%s' (tables=%s)", entry.name, entry.tables)

    def get(self, name: str) -> AggregateEntry | None:
        return self._aggregates.get(name)

    def mark_active(self, name: str) -> None:
        """Mark an aggregate as built on the backend."""
        if name in self._aggregates:
            self._aggregates[name].active = True
            self._save()

    def record_hit(self, name: str) -> None:
        if name in self._aggregates:
            self._aggregates[name].hit_count += 1
            self._save()

    def remove(self, name: str) -> None:
        self._aggregates.pop(name, None)
        self._save()

    def list_aggregates(self) -> list[dict[str, Any]]:
        """Return all aggregate entries as plain dicts (for the rewriter)."""
        return [e.to_dict() for e in self._aggregates.values()]

    def list_suggestions(self) -> list[AggregateEntry]:
        """Return aggregates that have been suggested but not yet built."""
        return [e for e in self._aggregates.values() if not e.active]

    def list_active(self) -> list[AggregateEntry]:
        return [e for e in self._aggregates.values() if e.active]

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _save(self) -> None:
        data = {name: entry.to_dict() for name, entry in self._aggregates.items()}
        tmp = self._path.with_suffix(".tmp")
        with tmp.open("w") as fh:
            json.dump(data, fh, indent=2)
        tmp.replace(self._path)

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            with self._path.open() as fh:
                data = json.load(fh)
            self._aggregates = {
                name: AggregateEntry.from_dict(entry)
                for name, entry in data.items()
            }
            logger.info("AggregateRegistry: loaded %d entries", len(self._aggregates))
        except Exception as exc:
            logger.warning("Failed to load aggregate registry: %s", exc)
