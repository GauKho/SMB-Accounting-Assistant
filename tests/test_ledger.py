"""Tests for Task 4: Ledger (core/ledger.py).

TDD: nhung test nay phai FAIL truoc khi core/ledger.py ton tai.
CSDL o tmp_path.
"""

from __future__ import annotations

from datetime import date
import json

import pytest

from core.db import connect, ensure_schema
from core.errors import DomainError
from core.ledger import Ledger
from core.schemas import Invoice, InvoiceLine
from config import Settings


def _settings() -> Settings:
    return Settings(_env_file=None)


def _today() -> date:
    return date(2026, 6, 15)


def _valid_invoice(invoice_number: str = "0000123", invoice_symbol: str = "1C26TAA") -> Invoice:
    """Hoa don hop luat: 2 dong, thue 10%, tat ca luat dat (khong reject)."""
    return Invoice(
        seller_name="Cong ty TNHH A",
        seller_tax_id="0101234567",
        buyer_name="Cong ty B",
        invoice_symbol=invoice_symbol,
        invoice_number=invoice_number,
        invoice_date="2026-06-15",
        doc_type="gtgt",
        subtotal=20_000_000,
        vat_amount=2_000_000,
        vat_rate=0.1,
        total_amount=22_000_000,
        lines=[
            InvoiceLine(description="Hang hoa A", quantity=1, unit_price=10_000_000, amount=10_000_000, vat_rate=0.1),
            InvoiceLine(description="Hang hoa B", quantity=2, unit_price=5_000_000, amount=10_000_000, vat_rate=0.1),
        ],
    )


def _ledger(tmp_path):
    conn = connect(tmp_path / "ledger.db")
    ensure_schema(conn)
    return Ledger(conn, today=_today, settings=_settings())


def test_add_entry_writes_entry_invoice_items_audit(tmp_path):
    ledger = _ledger(tmp_path)
    result = ledger.add_entry(_valid_invoice(), "dien_nuoc", "key-1", "actor", ["KIEM DUYET"])
    assert result == {"entry_id": 1, "created": True}
    row = ledger.conn.execute("SELECT * FROM entries WHERE id = 1").fetchone()
    assert dict(row) == {
        "id": 1,
        "invoice_id": 1,
        "entry_date": "2026-06-15",
        "category": "dien_nuoc",
        "subtotal": 20_000_000,
        "vat_amount": 2_000_000,
        "total_amount": 22_000_000,
        "total_mismatch": 0,
        "note": None,
        "version": 1,
        "vendor": "Cong ty TNHH A",
    }
    items = ledger.conn.execute("SELECT count(*) AS c FROM invoice_items WHERE invoice_id = 1").fetchone()
    assert items["c"] == 2
    audit = ledger.conn.execute(
        "SELECT action, actor, entry_id, idem_key, reasons FROM audit_log WHERE entry_id = 1"
    ).fetchone()
    assert audit["action"] == "add"
    assert audit["actor"] == "actor"
    assert audit["entry_id"] == 1
    assert audit["idem_key"] == "key-1"
    assert "KIEM DUYET" in audit["reasons"]


def test_same_key_returns_previous_result_created_false(tmp_path):
    ledger = _ledger(tmp_path)
    invoice = _valid_invoice()
    r1 = ledger.add_entry(invoice, "dien_nuoc", "key-1", "actor", [])
    assert r1 == {"entry_id": 1, "created": True}
    r2 = ledger.add_entry(invoice, "dien_nuoc", "key-1", "actor", [])
    assert r2 == {"entry_id": 1, "created": False}
    count = ledger.conn.execute("SELECT count(*) AS c FROM entries").fetchone()["c"]
    assert count == 1


def test_duplicate_invoice_other_key(tmp_path):
    ledger = _ledger(tmp_path)
    invoice = _valid_invoice()
    ledger.add_entry(invoice, "dien_nuoc", "key-1", "actor", [])
    with pytest.raises(DomainError) as exc:
        ledger.add_entry(invoice, "van_chuyen", "key-2", "actor", [])
    assert exc.value.code == "DUPLICATE_INVOICE"
    assert "1" in str(exc.value)
    count = ledger.conn.execute("SELECT count(*) AS c FROM entries").fetchone()["c"]
    assert count == 1


def test_missing_key_field_is_invalid_invoice(tmp_path):
    ledger = _ledger(tmp_path)
    invoice = _valid_invoice()
    invoice.invoice_symbol = None
    with pytest.raises(DomainError) as exc:
        ledger.add_entry(invoice, "dien_nuoc", "key-1", "actor", [])
    assert exc.value.code == "INVALID_INVOICE"


def test_bad_category(tmp_path):
    ledger = _ledger(tmp_path)
    with pytest.raises(DomainError) as exc:
        ledger.add_entry(_valid_invoice(), "khong_co_danh_muc", "key-1", "actor", [])
    assert exc.value.code == "BAD_CATEGORY"


def test_mismatched_totals_stored_as_on_invoice(tmp_path):
    ledger = _ledger(tmp_path)
    invoice = _valid_invoice()
    invoice.subtotal = 100_000
    invoice.vat_amount = 10_000
    invoice.vat_rate = 0.1
    invoice.total_amount = 999_000
    invoice.lines = [
        InvoiceLine(description="Hang lech tong", quantity=1, unit_price=100_000, amount=100_000, vat_rate=0.1),
    ]
    result = ledger.add_entry(invoice, "dien_nuoc", "key-1", "actor", ["TOTAL_MATCH"])
    assert result == {"entry_id": 1, "created": True}
    row = ledger.conn.execute("SELECT total_amount, total_mismatch FROM entries WHERE id = 1").fetchone()
    assert row["total_amount"] == 999_000
    assert row["total_mismatch"] == 1
    audit = ledger.conn.execute("SELECT reasons FROM audit_log WHERE entry_id = 1").fetchone()
    assert "TOTAL_MATCH" in audit["reasons"]


def test_update_category_bumps_version_and_audits(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.add_entry(_valid_invoice(), "dien_nuoc", "key-1", "actor", [])
    result = ledger.update_entry(1, {"category": "van_chuyen"}, 1, "key-upd-1", "actor")
    assert result == {"entry_id": 1, "version": 2}
    row = ledger.conn.execute("SELECT category, version FROM entries WHERE id = 1").fetchone()
    assert row["category"] == "van_chuyen"
    assert row["version"] == 2
    audits = ledger.conn.execute("SELECT action, before, after FROM audit_log ORDER BY id").fetchall()
    assert [a["action"] for a in audits] == ["add", "update"]
    after = json.loads(audits[1]["after"])
    assert after["category"] == "van_chuyen"
    assert after["version"] == 2
    before = json.loads(audits[1]["before"])
    assert before["category"] == "dien_nuoc"
    assert before["version"] == 1


def test_update_version_conflict(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.add_entry(_valid_invoice(), "dien_nuoc", "key-1", "actor", [])
    with pytest.raises(DomainError) as exc:
        ledger.update_entry(1, {"category": "van_chuyen"}, 99, "key-upd-2", "actor")
    assert exc.value.code == "VERSION_CONFLICT"
    assert ledger.conn.execute("SELECT version FROM entries WHERE id = 1").fetchone()["version"] == 1


def test_update_patch_amount_rejected(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.add_entry(_valid_invoice(), "dien_nuoc", "key-1", "actor", [])
    with pytest.raises(DomainError) as exc:
        ledger.update_entry(1, {"total_amount": 5}, 1, "key-upd-3", "actor")
    assert exc.value.code == "INVALID_PATCH"


def test_update_not_found(tmp_path):
    ledger = _ledger(tmp_path)
    with pytest.raises(DomainError) as exc:
        ledger.update_entry(9999, {"category": "dien_nuoc"}, 1, "key-upd-4", "actor")
    assert exc.value.code == "NOT_FOUND"


def test_list_entries_filters_and_limit(tmp_path):
    ledger = _ledger(tmp_path)
    a = _valid_invoice("N001", "S1")
    a.seller_name = "Cong ty A"
    b = _valid_invoice("N002", "S2")
    b.seller_name = "Cong ty B"
    b.invoice_date = "2026-06-10"
    b.seller_tax_id = "0101234567"
    ledger.add_entry(a, "dien_nuoc", "k-a", "actor", [])
    ledger.add_entry(b, "van_chuyen", "k-b", "actor", [])

    all_entries = ledger.list_entries()["entries"]
    assert len(all_entries) == 2
    expected_keys = {
        "id", "invoice_id", "entry_date", "category", "subtotal", "vat_amount",
        "total_amount", "total_mismatch", "note", "version", "vendor",
        "invoice_symbol", "invoice_number",
    }
    assert set(all_entries[0]) == expected_keys

    by_tax = ledger.list_entries(seller_tax_id="0101234567")["entries"]
    assert len(by_tax) == 2
    by_symbol = ledger.list_entries(invoice_symbol="S1")["entries"]
    assert len(by_symbol) == 1 and by_symbol[0]["invoice_number"] == "N001"
    by_number = ledger.list_entries(invoice_number="N002")["entries"]
    assert len(by_number) == 1 and by_number[0]["vendor"] == "Cong ty B"
    by_vendor = ledger.list_entries(vendor="Cong ty A")["entries"]
    assert len(by_vendor) == 1 and by_vendor[0]["invoice_symbol"] == "S1"
    by_date = ledger.list_entries(date_from="2026-06-11")["entries"]
    assert len(by_date) == 1 and by_date[0]["entry_date"] == "2026-06-15"
    by_date_to = ledger.list_entries(date_to="2026-06-10")["entries"]
    assert len(by_date_to) == 1 and by_date_to[0]["entry_date"] == "2026-06-10"
    limited = ledger.list_entries(limit=1)["entries"]
    assert len(limited) == 1

    with pytest.raises(DomainError) as exc:
        ledger.list_entries(limit=51)
    assert exc.value.code == "BAD_RANGE"

    with pytest.raises(DomainError) as exc:
        ledger.list_entries(date_from="2026-06-20", date_to="2026-06-10")
    assert exc.value.code == "BAD_RANGE"


def test_update_entry_same_key_twice_is_idempotent(tmp_path):
    ledger = _ledger(tmp_path)
    ledger.add_entry(_valid_invoice(), "dien_nuoc", "key-1", "actor", [])
    first = ledger.update_entry(1, {"category": "van_chuyen"}, 1, "key-upd-1", "actor")
    again = ledger.update_entry(1, {"category": "van_chuyen"}, 1, "key-upd-1", "actor")
    assert again == first == {"entry_id": 1, "version": 2}
    assert ledger.conn.execute("SELECT version FROM entries WHERE id = 1").fetchone()["version"] == 2
    updates = ledger.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'update'").fetchone()[0]
    assert updates == 1


def test_add_entry_rejects_malformed_seller_tax_id(tmp_path):
    # TAX_ID_FORMAT is only `review`, but the invoices table CHECKs the MST length; an approved
    # malformed MST must come back as INVALID_INVOICE, not as a raw sqlite IntegrityError.
    ledger = _ledger(tmp_path)
    inv = _valid_invoice().model_copy(update={"seller_tax_id": "03123456789"})
    with pytest.raises(DomainError) as exc:
        ledger.add_entry(inv, "dien_nuoc", "key-bad-mst", "actor", [])
    assert exc.value.code == "INVALID_INVOICE"
    assert ledger.conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0



def _three_entries(tmp_path):
    """2 van_chuyen in Nov 2026 (ABC 1.100.000 + XYZ 2.200.000 incl. VAT) and 1 dien_nuoc in Dec 2026."""
    ledger = _ledger(tmp_path)
    rows = [("Công ty TNHH Vận Tải ABC", "0000123", "2026-11-05", "van_chuyen", 1_000_000),
            ("Cty XYZ", "0000124", "2026-11-20", "van_chuyen", 2_000_000),
            ("Điện lực HN", "0000125", "2026-12-02", "dien_nuoc", 500_000)]
    for vendor, number, day, cat, amount in rows:
        inv = _valid_invoice(number).model_copy(update={
            "seller_name": vendor, "invoice_date": day, "subtotal": amount, "vat_amount": amount // 10,
            "total_amount": amount + amount // 10, "lines": [], "vat_rate": 0.1})
        ledger.add_entry(inv, cat, f"k-{number}", "actor", [])
    return ledger


def test_query_summary_none_totals_all(tmp_path):
    out = _three_entries(tmp_path).query_summary()
    assert out["rows"] == [{"key": None, "count": 3, "subtotal": 3_500_000, "vat_amount": 350_000, "total_amount": 3_850_000}]


def test_query_summary_group_by_category_month_vendor(tmp_path):
    ledger = _three_entries(tmp_path)
    by_cat = {r["key"]: r["total_amount"] for r in ledger.query_summary(group_by="category")["rows"]}
    assert by_cat == {"van_chuyen": 3_300_000, "dien_nuoc": 550_000}
    by_month = {r["key"]: r["count"] for r in ledger.query_summary(group_by="month")["rows"]}
    assert by_month == {"2026-11": 2, "2026-12": 1}
    by_vendor = {r["key"]: r["total_amount"] for r in ledger.query_summary(group_by="vendor")["rows"]}
    assert by_vendor["Cty XYZ"] == 2_200_000 and len(by_vendor) == 3


def test_query_summary_filters_dates_and_category(tmp_path):
    out = _three_entries(tmp_path).query_summary(date_from="2026-11-01", date_to="2026-11-30", category="van_chuyen")
    assert out["rows"][0]["count"] == 2 and out["date_from"] == "2026-11-01" and out["date_to"] == "2026-11-30"


def test_query_summary_empty_ledger_returns_no_rows(tmp_path):
    assert _ledger(tmp_path).query_summary(group_by="category")["rows"] == []


@pytest.mark.parametrize("kwargs,code", [
    ({"date_from": "2026-12-01", "date_to": "2026-11-01"}, "BAD_RANGE"),
    ({"date_from": "2026-13-01"}, "BAD_RANGE"),
    ({"group_by": "tuan"}, "BAD_GROUP_BY"),
    ({"category": "khong_co"}, "BAD_CATEGORY"),
])
def test_query_summary_errors(tmp_path, kwargs, code):
    with pytest.raises(DomainError) as exc:
        _ledger(tmp_path).query_summary(**kwargs)
    assert exc.value.code == code


def test_list_entries_vendor_partial_case_insensitive(tmp_path):
    assert len(_three_entries(tmp_path).list_entries(vendor="abc")["entries"]) == 1


def test_list_entries_vendor_wildcards_are_literal(tmp_path):
    ledger = _three_entries(tmp_path)
    assert ledger.list_entries(vendor="%")["entries"] == []
    assert ledger.list_entries(vendor="_")["entries"] == []


def test_list_entries_invoice_number_ignores_leading_zeros(tmp_path):
    ledger = _three_entries(tmp_path)
    assert len(ledger.list_entries(invoice_number="123")["entries"]) == 1
    assert len(ledger.list_entries(invoice_number="0123")["entries"]) == 1


@pytest.mark.parametrize("limit", [0, -1])
def test_list_entries_negative_or_zero_limit_rejected(tmp_path, limit):
    with pytest.raises(DomainError) as exc:
        _ledger(tmp_path).list_entries(limit=limit)
    assert exc.value.code == "BAD_RANGE"


def test_list_entries_total_counts_before_limit(tmp_path):
    out = _three_entries(tmp_path).list_entries(limit=1)
    assert len(out["entries"]) == 1 and out["total"] == 3


def test_add_entry_duplicate_ignores_leading_zeros(tmp_path):
    ledger = _three_entries(tmp_path)
    inv = _valid_invoice("123").model_copy(update={"seller_name": "Công ty TNHH Vận Tải ABC"})
    with pytest.raises(DomainError) as exc:
        ledger.add_entry(inv, "van_chuyen", "k-new", "actor", [])
    assert exc.value.code == "DUPLICATE_INVOICE"


@pytest.mark.parametrize("vendor", ["điện lực", "ĐIỆN LỰC", "dien luc"])
def test_list_entries_vendor_matches_vietnamese_case_and_accents(tmp_path, vendor):
    assert len(_three_entries(tmp_path).list_entries(vendor=vendor)["entries"]) == 1


def test_list_entries_newest_first_beyond_limit(tmp_path):
    ledger = _ledger(tmp_path)
    for i in range(3):
        ledger.add_entry(_valid_invoice(f"N{i:03}", "S1"), "dien_nuoc", f"k-{i}", "actor", [])
    oldest = ledger.list_entries(limit=2)
    newest = ledger.list_entries(limit=2, newest_first=True)
    assert [e["invoice_number"] for e in oldest["entries"]] == ["N000", "N001"]
    assert [e["invoice_number"] for e in newest["entries"]] == ["N002", "N001"]
    assert newest["total"] == 3


@pytest.mark.parametrize("no_filter", ["none", "None", ""])
def test_query_summary_category_none_means_all(tmp_path, no_filter):
    # real LLM (smoke 14/12) sent category="none", copying group_by's "none", to mean "all categories"
    ledger = _three_entries(tmp_path)
    assert ledger.query_summary(category=no_filter) == ledger.query_summary()
