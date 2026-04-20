"""Tests for the aggregate detection and registry."""

import tempfile
import pytest
from sql_gateway.aggregates.registry import AggregateEntry, AggregateRegistry
from sql_gateway.aggregates.detector import AggregateDetector


def make_registry(tmp_path) -> AggregateRegistry:
    return AggregateRegistry(state_dir=str(tmp_path / "agg_state"))


class TestAggregateRegistry:
    def test_add_and_get(self, tmp_path):
        reg = make_registry(tmp_path)
        entry = AggregateEntry(
            name="agg__abc",
            tables={"orders"},
            group_cols=["status"],
            agg_funcs=["COUNT"],
            ddl="CREATE TABLE agg__abc AS SELECT status, COUNT(*) FROM orders GROUP BY status;",
        )
        reg.add(entry)
        fetched = reg.get("agg__abc")
        assert fetched is not None
        assert fetched.tables == {"orders"}

    def test_mark_active(self, tmp_path):
        reg = make_registry(tmp_path)
        entry = AggregateEntry(
            name="agg__test",
            tables={"t"},
            group_cols=["col"],
            agg_funcs=["SUM"],
            ddl="CREATE TABLE agg__test AS SELECT col, SUM(v) FROM t GROUP BY col;",
        )
        reg.add(entry)
        assert not reg.get("agg__test").active
        reg.mark_active("agg__test")
        assert reg.get("agg__test").active

    def test_persistence(self, tmp_path):
        reg = make_registry(tmp_path)
        entry = AggregateEntry(
            name="agg__persist",
            tables={"sales"},
            group_cols=["region"],
            agg_funcs=["SUM", "COUNT"],
            ddl="CREATE TABLE agg__persist AS SELECT region, SUM(amount), COUNT(*) FROM sales GROUP BY region;",
        )
        reg.add(entry)

        # Load a second registry from the same dir
        reg2 = AggregateRegistry(state_dir=str(tmp_path / "agg_state"))
        assert reg2.get("agg__persist") is not None


class TestAggregateDetector:
    def test_no_suggestion_below_threshold(self, tmp_path):
        reg = make_registry(tmp_path)
        detector = AggregateDetector(reg, min_query_count=5)

        sql = "SELECT status, COUNT(*) FROM orders GROUP BY status"
        for _ in range(4):
            result = detector.observe_and_register(sql)
        assert result is None

    def test_suggestion_at_threshold(self, tmp_path):
        reg = make_registry(tmp_path)
        detector = AggregateDetector(reg, min_query_count=3)

        sql = "SELECT status, COUNT(*) FROM orders GROUP BY status"
        suggestion = None
        for _ in range(3):
            suggestion = detector.observe_and_register(sql)

        assert suggestion is not None
        assert "orders" in suggestion.tables
        assert "status" in suggestion.group_cols
        assert "COUNT" in suggestion.agg_funcs
        assert "CREATE TABLE" in suggestion.ddl

    def test_non_aggregate_query_ignored(self, tmp_path):
        reg = make_registry(tmp_path)
        detector = AggregateDetector(reg, min_query_count=1)

        sql = "SELECT id, name FROM users WHERE id = 1"
        result = detector.observe_and_register(sql)
        assert result is None  # no GROUP BY or aggregate functions

    def test_duplicate_suggestion_not_repeated(self, tmp_path):
        reg = make_registry(tmp_path)
        detector = AggregateDetector(reg, min_query_count=2)

        sql = "SELECT region, SUM(amount) FROM sales GROUP BY region"
        suggestions = []
        for _ in range(5):
            s = detector.observe_and_register(sql)
            if s:
                suggestions.append(s)

        # Should only suggest once even though we saw it 5 times
        assert len(suggestions) == 1
