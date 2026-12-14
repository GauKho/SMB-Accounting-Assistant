"""check_report_sql: one SELECT on the report views, forced LIMIT 201 (spec 5.3)."""

import pytest

from core.errors import DomainError
from core.report_sql import ALLOWED_VIEWS, MAX_ROWS, check_report_sql

DIALECTS = ["sqlite", "postgres"]


def _code(sql, dialect="sqlite"):
    with pytest.raises(DomainError) as e:
        check_report_sql(sql, dialect)
    return e.value.code


def test_constants():
    assert ALLOWED_VIEWS == {"v_entries", "v_invoice_items"}
    assert MAX_ROWS == 200


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("sql", [
    "SELECT category, SUM(total_amount) AS tong_dong FROM v_entries GROUP BY category",
    "SELECT vendor FROM v_entries UNION ALL SELECT vendor FROM v_invoice_items",
    "WITH t AS (SELECT * FROM v_entries) SELECT * FROM t",
    "SELECT * FROM (SELECT description, SUM(amount) AS tong_dong FROM v_invoice_items GROUP BY 1) x",
])
def test_accepts_select_on_views(sql, dialect):
    assert "LIMIT 201" in check_report_sql(sql, dialect).upper()


@pytest.mark.parametrize("sql", ["SELECT * FROM V_ENTRIES", 'SELECT * FROM "v_entries"', "SELECT * FROM main.v_entries"])
def test_view_name_spellings_accepted(sql):
    assert "LIMIT 201" in check_report_sql(sql)


@pytest.mark.parametrize("sql", ["SELECT * FROM main.entries", "SELECT * FROM temp.v_entries"])
def test_view_name_spellings_rejected(sql):
    assert _code(sql) == "SQL_REJECTED"


@pytest.mark.parametrize("sql", [
    "SELECT 1; DELETE FROM entries",
    "DELETE FROM v_entries",
    "UPDATE entries SET category='x'",
    "INSERT INTO entries(id) VALUES (1)",
    "DROP TABLE entries",
    "ATTACH DATABASE 'x' AS y",
    "PRAGMA table_info(entries)",
    "WITH d AS (DELETE FROM entries RETURNING *) SELECT * FROM d",
    "SELECT * FROM entries",
    "SELECT * FROM invoices",
    "SELECT * FROM sqlite_master",
    "SELECT * FROM v_entries WHERE id IN (SELECT id FROM entries)",
])
def test_rejects(sql):
    assert _code(sql) in ("SQL_REJECTED", "SQL_PARSE")
    if not sql.startswith(("ATTACH", "PRAGMA")):
        assert _code(sql) == "SQL_REJECTED"


def test_parse_error():
    assert _code("SELEC * FORM") == "SQL_PARSE"


def test_limit_is_forced_even_with_own_limit():
    out = check_report_sql("SELECT * FROM v_entries LIMIT 5000")
    assert out.upper().rstrip().endswith("LIMIT 201")
