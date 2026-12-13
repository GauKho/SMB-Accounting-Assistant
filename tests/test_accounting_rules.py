"""Tests for Task 2: 8 luật kiểm tra hóa đơn (core/accounting_rules.py).

TDD: những test này phải FAIL trước khi core/accounting_rules.py tồn tại.
"""

import re
from datetime import date, timedelta


from core.accounting_rules import (
    PATCH_FIELDS,
    validate,
    totals_mismatch,
    patch_allowed,
)
from core.schemas import Invoice, InvoiceLine
from config import Settings


def _settings() -> Settings:
    return Settings(_env_file=None)


def _today() -> date:
    return date(2026, 6, 15)


def _valid_invoice() -> Invoice:
    """Hóa đơn mẫu hợp lệ: 2 dòng, thuế 10%, mọi luật đạt."""
    return Invoice(
        seller_name="Cong ty TNHH A",
        seller_tax_id="0101234567",
        buyer_name="Cong ty B",
        buyer_tax_id="0109876543",
        invoice_symbol="1C26TAA",
        invoice_number="0000123",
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


def _codes(results):
    return [r.code for r in results]


def test_valid_invoice_all_checks_pass():
    invoice = _valid_invoice()
    results = validate(invoice, today=_today(), settings=_settings())
    assert len(results) == 9
    assert _codes(results) == [
        "TOTAL_UNREADABLE",
        "LINE_AMOUNT",
        "TOTAL_MATCH",
        "VAT_MATCH",
        "VAT_RATE_VALID",
        "TAX_ID_FORMAT",
        "DATE_RANGE",
        "REQUIRED_FIELDS",
        "BUYER_INFO",
    ]
    for r in results:
        assert r.failed is False
    assert results[0].severity == "reject"  # TOTAL_UNREADABLE
    for r in results[1:]:
        assert r.severity == "review"


def test_line_amount_off_by_two():
    invoice = _valid_invoice()
    # Lech 2 dong > dung sai 1 -> LINE_AMOUNT failed
    invoice.lines[0].amount = 10_000_000
    invoice.lines[0].unit_price = 10_000_002
    invoice.lines[0].quantity = 1
    results = validate(invoice, today=_today(), settings=_settings())
    line_amount = [r for r in results if r.code == "LINE_AMOUNT"][0]
    assert line_amount.failed is True
    assert line_amount.severity == "review"

    # Lech 1 dong -> dat
    invoice.lines[0].unit_price = 10_000_001
    results = validate(invoice, today=_today(), settings=_settings())
    line_amount = [r for r in results if r.code == "LINE_AMOUNT"][0]
    assert line_amount.failed is False


def test_total_match():
    invoice = _valid_invoice()
    # Tong sai 2 dong -> TOTAL_MATCH failed
    invoice.total_amount = 22_000_002
    results = validate(invoice, today=_today(), settings=_settings())
    total_match = [r for r in results if r.code == "TOTAL_MATCH"][0]
    assert total_match.failed is True
    assert total_match.severity == "review"

    # Sai 1 dong -> dat (duoc bo dung boi dung sai)
    invoice.total_amount = 22_000_001
    results = validate(invoice, today=_today(), settings=_settings())
    total_match = [r for r in results if r.code == "TOTAL_MATCH"][0]
    assert total_match.failed is False


def test_vat_match_rounding():
    invoice = _valid_invoice()
    # round(subtotal * rate) = 2.000.000; vat_amount sai 1 dong -> dat
    invoice.vat_amount = 2_000_001
    invoice.total_amount = invoice.subtotal + invoice.vat_amount
    results = validate(invoice, today=_today(), settings=_settings())
    vat_match = [r for r in results if r.code == "VAT_MATCH"][0]
    assert vat_match.failed is False

    # Sai 2 dong -> loi
    invoice.vat_amount = 2_000_002
    invoice.total_amount = invoice.subtotal + invoice.vat_amount
    results = validate(invoice, today=_today(), settings=_settings())
    vat_match = [r for r in results if r.code == "VAT_MATCH"][0]
    assert vat_match.failed is True


def test_vat_rate_valid():
    # 0.08 dat
    invoice = _valid_invoice()
    invoice.vat_rate = 0.08
    results = validate(invoice, today=_today(), settings=_settings())
    assert [r for r in results if r.code == "VAT_RATE_VALID"][0].failed is False

    # 0.07 loi
    invoice.vat_rate = 0.07
    results = validate(invoice, today=_today(), settings=_settings())
    assert [r for r in results if r.code == "VAT_RATE_VALID"][0].failed is True

    # dong KCT khong co thue suat thi dat
    invoice.vat_rate = None
    invoice.lines[0].vat_rate, invoice.lines[0].vat_label = None, "KCT"
    results = validate(invoice, today=_today(), settings=_settings())
    assert [r for r in results if r.code == "VAT_RATE_VALID"][0].failed is False

    # nhung mot dong KCT khong che duoc dong khac co thue suat sai
    invoice.lines[1].vat_rate = 0.12
    results = validate(invoice, today=_today(), settings=_settings())
    assert [r for r in results if r.code == "VAT_RATE_VALID"][0].failed is True


def test_vat_rules_use_line_rates_when_header_rate_missing():
    """Parsers set only per-line rates; the rules must still check them."""
    invoice = _valid_invoice()
    invoice.vat_rate = None
    invoice.lines[0].vat_rate = 0.12
    results = {r.code: r for r in validate(invoice, today=_today(), settings=_settings())}
    assert results["VAT_RATE_VALID"].failed is True

    invoice = _valid_invoice()
    invoice.vat_rate = None
    invoice.vat_amount += 300_000
    invoice.total_amount += 300_000
    results = {r.code: r for r in validate(invoice, today=_today(), settings=_settings())}
    assert results["VAT_MATCH"].failed is True and results["TOTAL_MATCH"].failed is False


def test_vat_match_mixed_rates_and_kct():
    invoice = _valid_invoice()  # two lines of 10.000.000
    invoice.vat_rate = None
    invoice.lines[0].vat_rate = 0.08
    invoice.lines[1].vat_rate, invoice.lines[1].vat_label = None, "KCT"
    invoice.vat_amount = 800_000
    invoice.total_amount = invoice.subtotal + invoice.vat_amount
    results = {r.code: r for r in validate(invoice, today=_today(), settings=_settings())}
    assert not results["VAT_MATCH"].failed and not results["VAT_RATE_VALID"].failed


def test_tax_id_format():
    for tax_id in ("0101234567", "0101234567-001"):
        invoice = _valid_invoice()
        invoice.seller_tax_id = tax_id
        results = validate(invoice, today=_today(), settings=_settings())
        assert [r for r in results if r.code == "TAX_ID_FORMAT"][0].failed is False, tax_id

    for tax_id in ("010123456", "0101234567-01", "0101234567-0001", "A101234567"):
        invoice = _valid_invoice()
        invoice.seller_tax_id = tax_id
        results = validate(invoice, today=_today(), settings=_settings())
        assert [r for r in results if r.code == "TAX_ID_FORMAT"][0].failed is True, tax_id


def test_date_range():
    today = _today()
    # Ngay mai -> loi
    invoice = _valid_invoice()
    invoice.invoice_date = (today + timedelta(days=1)).isoformat()
    results = validate(invoice, today=today, settings=_settings())
    assert [r for r in results if r.code == "DATE_RANGE"][0].failed is True

    # 366 ngay truoc -> loi
    invoice.invoice_date = (today - timedelta(days=366)).isoformat()
    results = validate(invoice, today=today, settings=_settings())
    assert [r for r in results if r.code == "DATE_RANGE"][0].failed is True

    # 365 ngay truoc -> dat (gioi han da duoc phep)
    invoice.invoice_date = (today - timedelta(days=365)).isoformat()
    results = validate(invoice, today=today, settings=_settings())
    assert [r for r in results if r.code == "DATE_RANGE"][0].failed is False

    # Hom nay -> dat
    invoice.invoice_date = today.isoformat()
    results = validate(invoice, today=today, settings=_settings())
    assert [r for r in results if r.code == "DATE_RANGE"][0].failed is False


def test_required_fields_missing_symbol():
    invoice = _valid_invoice()
    invoice.invoice_symbol = None
    results = validate(invoice, today=_today(), settings=_settings())
    required = [r for r in results if r.code == "REQUIRED_FIELDS"][0]
    assert required.failed is True
    assert required.severity == "review"


def test_total_unreadable_is_reject():
    invoice = _valid_invoice()
    invoice.total_amount = None
    results = validate(invoice, today=_today(), settings=_settings())
    unreadable = [r for r in results if r.code == "TOTAL_UNREADABLE"][0]
    assert unreadable.failed is True
    assert unreadable.severity == "reject"


def test_totals_mismatch_flag():
    invoice = _valid_invoice()
    assert totals_mismatch(invoice) is False

    invoice.total_amount = 22_000_002  # TOTAL_MATCH lech
    assert totals_mismatch(invoice) is True

    invoice = _valid_invoice()
    invoice.vat_amount = 2_000_002  # VAT_MATCH lech
    invoice.total_amount = invoice.subtotal + invoice.vat_amount
    assert totals_mismatch(invoice) is True


def test_patch_allowed():
    assert patch_allowed({"category": "x"}) is True
    assert patch_allowed({"note": "ghi chu"}) is True
    assert patch_allowed({"category": "x", "note": "y"}) is True
    assert patch_allowed({}) is True
    assert patch_allowed({"total_amount": 1}) is False
    assert patch_allowed({"category": "x", "total_amount": 1}) is False


def test_patch_fields_constant():
    assert PATCH_FIELDS == frozenset({"category", "note"})


def _buyer(inv, tax_id, shop=""):
    settings = Settings(_env_file=None, shop_tax_id=shop)
    checks = validate(inv.model_copy(update={"buyer_tax_id": tax_id}), today=_today(), settings=settings)
    return {c.code: c for c in checks}["BUYER_INFO"]


def test_buyer_info():
    inv = _valid_invoice()
    r = _buyer(inv, None)
    assert r.failed and r.severity == "review" and "Phu luc ND 254, muc 4" in r.detail
    assert _buyer(inv, "12345").failed  # sai dinh dang
    assert _buyer(inv, "0312345678", shop="0399999999").detail == "ma so nguoi mua khac SHOP_TAX_ID"
    assert not _buyer(inv, "0312345678-001", shop="0312345678001").failed  # chi so chu so
    assert not _buyer(inv, "0312 345 678", shop="0312345678").failed  # khoang trang tu PDF
    assert not _buyer(inv, "001099012345", shop="001099012345").failed  # CCCD 12 so
    r = _buyer(inv, "0312345678")
    assert not r.failed and "chua khai SHOP_TAX_ID" in r.detail
    for tax_id in (None, "12345", "0312345678"):  # detail khong chua day so
        assert not re.search(r"\d{5,}", _buyer(inv, tax_id, shop="0399999999").detail or "")


def test_buyer_info_applies_to_ban_le():
    inv = _valid_invoice().model_copy(update={"doc_type": "ban_le"})
    assert _buyer(inv, None).failed


def test_buyer_info_is_last_and_old_order_kept():
    from core.accounting_rules import CHECK_ORDER

    assert CHECK_ORDER[-1] == "BUYER_INFO" and len(CHECK_ORDER) == 9


def test_tax_id_format_detail_has_no_digits():
    inv = _valid_invoice().model_copy(update={"seller_tax_id": "03123456789"})
    r = {c.code: c for c in validate(inv, today=_today(), settings=_settings())}["TAX_ID_FORMAT"]
    assert r.failed and not re.search(r"\d{5,}", r.detail)
