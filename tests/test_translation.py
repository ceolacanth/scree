"""Tests for the SQL translation layer."""

import pytest
from sql_gateway.sql.translator import SQLTranslator, TranslationError


class TestSQLTranslator:
    def test_select_translates_to_duckdb(self):
        t = SQLTranslator("duckdb")
        result = t.translate("SELECT * FROM orders WHERE status = 'open'")
        assert "orders" in result
        assert "status" in result

    def test_mysql_date_function_translated(self):
        t = SQLTranslator("duckdb")
        sql = "SELECT DATE_FORMAT(created_at, '%Y-%m') AS month FROM orders GROUP BY month"
        result = t.translate(sql)
        assert result  # just confirm it produces output without raising

    def test_is_read_only_select(self):
        t = SQLTranslator("duckdb")
        assert t.is_read_only("SELECT 1") is True
        assert t.is_read_only("SELECT * FROM t") is True

    def test_is_read_only_insert(self):
        t = SQLTranslator("duckdb")
        assert t.is_read_only("INSERT INTO t VALUES (1)") is False

    def test_statement_type(self):
        t = SQLTranslator("duckdb")
        assert t.get_statement_type("SELECT 1") == "SELECT"
        assert t.get_statement_type("  insert INTO t VALUES (1)") == "INSERT"
        assert t.get_statement_type("create table foo (id int)") == "CREATE"

    def test_invalid_dialect_raises(self):
        with pytest.raises(ValueError):
            SQLTranslator("nonexistent_db")
