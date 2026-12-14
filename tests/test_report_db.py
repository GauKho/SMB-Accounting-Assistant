"""Report views + read-only runner (spec 5.3 layers 3-4, 5.4)."""

import hashlib
import sqlite3
import time

import pytest

from config import Settings
from core.errors import DomainError
from core.report_db import open_report_connection, report_schema, run_report
from tests.test_ledger import _ledger, _valid_invoice


@pytest.fixture
def settings(tmp_path):
    ledger = _ledger(tmp_path)
    rows = [("0000123", "2026-11-05", "van_chuyen", 1_000_000),
            ("0000124", "2026-11-20", "van_chuyen", 2_000_000),
            ("0000125", "2026-12-02", "dien_nuoc", 500_000)]
    for number, day, cat, amount in rows:
        inv = _valid_invoice(number).model_copy(update={
            "invoice_date": day, "subtotal": amount, "vat_amount": amount // 10, "total_amount": amount + amount // 10})
        ledger.add_entry(inv, cat, f"k-{number}", "actor", [])
    ledger.conn.close()
    return Settings(_env_file=None, database_path=tmp_path / "ledger.db")


def _sha(s):
    return hashlib.sha256(s.database_path.read_bytes()).hexdigest()


def _code(fn, *a):
    with pytest.raises(DomainError) as e:
        fn(*a)
    return e.value.code


def test_run_report_returns_rows(settings):
    out = run_report(settings, "SELECT category, SUM(total_amount) AS tong_dong FROM v_entries GROUP BY category ORDER BY 2 DESC")
    assert out == {"columns": ["category", "tong_dong"], "rows": [["van_chuyen", 3_300_000], ["dien_nuoc", 550_000]],
                   "truncated": False}


def test_invoice_items_view_joins_entries(settings):
    out = run_report(settings, "SELECT COUNT(*) AS n, COUNT(DISTINCT entry_id) AS e FROM v_invoice_items")
    assert out["rows"][0][1] == 3 and out["rows"][0][0] >= 3


def test_run_report_truncates(settings):
    out = run_report(settings, "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x < 500) SELECT x FROM n")
    assert len(out["rows"]) == 200 and out["truncated"] is True


def test_run_report_timeout(settings):
    t = time.monotonic()
    code = _code(run_report, settings, "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n) "
                                       "SELECT COUNT(*) FROM n", 0.5)
    assert code == "SQL_TIMEOUT" and time.monotonic() - t < 6


def test_sql_error_code(settings):
    assert _code(run_report, settings, "SELECT nope FROM v_entries") == "SQL_ERROR"


def test_authorizer_blocks_base_table_without_sqlglot(settings):
    conn = open_report_connection(settings)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("SELECT * FROM entries").fetchall()
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("SELECT seller_tax_id FROM invoices").fetchall()
    assert len(conn.execute("SELECT * FROM v_entries").fetchall()) == 3


def test_readonly_connection_cannot_write(settings):
    conn = open_report_connection(settings)
    conn.set_authorizer(None)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM entries")


def test_ledger_file_unchanged(settings):
    before = _sha(settings)
    run_report(settings, "SELECT * FROM v_entries")
    for bad in ("DELETE FROM entries", "SELECT * FROM entries", "DROP VIEW v_entries"):
        _code(run_report, settings, bad)
    assert _sha(settings) == before


def test_report_schema_lists_views_without_tax_ids(settings):
    text = report_schema(settings)
    assert "View: v_entries" in text and "View: v_invoice_items" in text and "đồng" in text
    assert "tax_id" not in text and "View: entries" not in text and "View: invoices" not in text


def test_unsupported_dialect(settings):
    s = settings.model_copy(update={"report_dialect": "postgres"})
    assert _code(open_report_connection, s) == "REPORT_DB_UNSUPPORTED"


def test_uppercase_view_name_runs(settings):
    assert len(run_report(settings, "SELECT * FROM V_ENTRIES")["rows"]) == 3


def test_huge_blob_is_refused(settings):
    t = time.monotonic()
    assert _code(run_report, settings, "SELECT length(randomblob(900000000)) AS n") == "SQL_ERROR"
    assert time.monotonic() - t < 2
