"""Tests for core/einvoice.py — pure-Python e-invoice readers (Task 3).

Fixtures live in tests/fixtures/einvoice/. All invoice data is fake.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from pypdf import PdfWriter

from core.einvoice import (
    parse_einvoice_xml,
    parse_pdf_text,
    parse_vnd,
    sniff,
)
from core.errors import DomainError

FIX = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "einvoice"


# ---------------------------------------------------------------- sniff ---


def test_sniff():
    assert sniff(b"%PDF-1.4 fake pdf") == "pdf"
    assert sniff(b"\xef\xbb\xbf<root />") == "xml"  # UTF-8 BOM then XML
    assert sniff(b"   <root />") == "xml"  # leading whitespace
    assert sniff(b"<DLHDon></DLHDon>") == "xml"
    assert sniff(b"plain text") == "other"
    assert sniff(b"") == "other"


# ------------------------------------------------------------- parse_vnd --


def test_parse_vnd_formats():
    assert parse_vnd("1.250.000") == 1_250_000
    assert parse_vnd("1.250.000,50") == 1_250_001  # round half up
    assert parse_vnd("1250000.00") == 1_250_000
    assert parse_vnd("1250000") == 1_250_000
    assert parse_vnd(None) is None


# ---------------------------------------------------------- parse_einvoice_xml ---


def test_parse_valid_xml():
    data = (FIX / "valid.xml").read_bytes()
    inv = parse_einvoice_xml(data)

    assert inv.invoice_symbol == "1C26TAA"
    assert inv.invoice_number == "0000123"
    assert inv.invoice_date == "2026-12-10"
    assert inv.seller_tax_id == "0101234567"
    assert inv.seller_name == "Cong ty TNHH Thuong Mai ABC"
    assert inv.buyer_tax_id == "0765432109"
    assert inv.buyer_name == "Cong ty TNHH Dich Vu XYZ"
    assert len(inv.lines) == 2
    assert inv.lines[0].description == "Dich vu thiet ke"
    assert inv.lines[0].quantity == 2.0
    assert inv.lines[0].unit_price == 10_000_000
    assert inv.lines[0].amount == 20_000_000
    assert inv.lines[0].vat_rate == 0.1
    assert inv.subtotal == 30_000_000
    assert inv.vat_amount == 3_000_000
    assert inv.total_amount == 33_000_000
    assert inv.field_conf["seller_tax_id"] == 1.0
    assert inv.field_conf["total_amount"] == 1.0
    assert inv.source == "xml"


def test_missing_tax_id_conf_zero():
    data = (FIX / "missing_tax_id.xml").read_bytes()
    inv = parse_einvoice_xml(data)

    assert inv.seller_tax_id is None
    assert inv.field_conf["seller_tax_id"] == 0.0
    assert inv.source == "xml"


def test_xml_entity_attack_is_unreadable():
    attack = (
        b'<?xml version="1.0"?>'
        b'<!DOCTYPE foo [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        b"<root>&x;</root>"
    )
    with pytest.raises(DomainError) as excinfo:
        parse_einvoice_xml(attack)
    assert excinfo.value.code == "UNREADABLE"


# ----------------------------------------------------------- parse_pdf_text ---


def test_parse_pdf_matches_xml():
    inv_xml = parse_einvoice_xml((FIX / "valid.xml").read_bytes())
    data = (FIX / "valid.pdf").read_bytes()
    inv_pdf = parse_pdf_text(data, max_pages=5)

    assert inv_pdf is not None
    assert inv_pdf.invoice_number == inv_xml.invoice_number
    assert inv_pdf.invoice_symbol == inv_xml.invoice_symbol  # duplicate check compares exact keys
    assert inv_pdf.seller_tax_id == inv_xml.seller_tax_id
    assert inv_pdf.seller_name == inv_xml.seller_name
    assert inv_pdf.field_conf["seller_name"] == 0.95
    assert inv_pdf.total_amount == inv_xml.total_amount
    assert (inv_pdf.subtotal, inv_pdf.vat_amount) == (inv_xml.subtotal, inv_xml.vat_amount)
    assert len(inv_pdf.lines) == len(inv_xml.lines)
    assert inv_pdf.source == "pdf_text"


def test_pdf_without_text_returns_none():
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    assert parse_pdf_text(buf.getvalue(), max_pages=1) is None


def test_pdf_reads_buyer():
    inv = parse_pdf_text((FIX / "valid.pdf").read_bytes(), max_pages=5)
    assert inv.buyer_name == "Cong ty TNHH Dich Vu XYZ"
    assert inv.buyer_tax_id == "0765432109"
    assert inv.seller_tax_id == "0101234567"


def _text_pdf(lines: list[str]) -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 800
    for line in lines:
        c.drawString(40, y, line)
        y -= 16
    c.save()
    return buf.getvalue()


def test_pdf_signature_box_is_not_buyer_section():
    # No buyer block; "Nguoi mua hang" only appears in the signature box (no colon, no MST after it).
    data = _text_pdf([
        "HOA DON DIEN TU", "Ky hieu: 1C26TAA", "So: 0000124", "Ngay: 2026-12-10",
        "Nguoi ban: Cong ty TNHH Thuong Mai ABC", "MST: 0101234567",
        "Ten hang So luong Don gia Thanh tien", "Dich vu thiet ke 2 10.000.000 20.000.000",
        "Tien thue suat 10%: 20.000.000", "Thue GTGT: 2.000.000", "Tong thanh toan: 22.000.000",
        "Nguoi mua hang          Nguoi ban hang",
    ])
    inv = parse_pdf_text(data, max_pages=1)
    assert inv.seller_tax_id == "0101234567"
    assert inv.buyer_tax_id is None and inv.buyer_name is None


def test_pdf_buyer_tax_id_stays_inside_buyer_block():
    # Buyer block has no MST; a footer MST (software vendor) must not become the buyer's.
    data = _text_pdf([
        "HOA DON DIEN TU", "Ky hieu: 1C26TAA", "So: 0000125", "Ngay: 2026-12-10",
        "Nguoi ban: Cong ty TNHH Thuong Mai ABC", "MST: 0101234567",
        "Nguoi mua: Khach le", "Dia chi: Ha Noi",
        "Ten hang So luong Don gia Thanh tien", "Dich vu thiet ke 2 10.000.000 20.000.000",
        "Tien thue suat 10%: 20.000.000", "Thue GTGT: 2.000.000", "Tong thanh toan: 22.000.000",
        "Phat hanh boi phan mem X - MST: 0100109106",
    ])
    inv = parse_pdf_text(data, max_pages=1)
    assert inv.buyer_name == "Khach le"
    assert inv.buyer_tax_id is None


def test_pdf_spaced_tax_ids_are_read_whole():
    data = _text_pdf([
        "HOA DON DIEN TU", "Ky hieu: 1C26TAA", "So: 0000126", "Ngay: 2026-12-10",
        "Nguoi ban: Cong ty TNHH Thuong Mai ABC", "Ma so thue: 0101 234 567",
        "Nguoi mua: Cong ty TNHH Dich Vu XYZ", "Ma so thue: 0765 432 109 - 001",
        "Ten hang So luong Don gia Thanh tien", "Dich vu thiet ke 2 10.000.000 20.000.000",
        "Tien thue suat 10%: 20.000.000", "Thue GTGT: 2.000.000", "Tong thanh toan: 22.000.000",
    ])
    inv = parse_pdf_text(data, max_pages=1)
    assert inv.seller_tax_id == "0101234567"
    assert inv.buyer_tax_id == "0765432109-001"


def test_sniff_image():
    from core.einvoice import sniff
    assert sniff(b"\xff\xd8\xff\xe0anh") == "image"
    assert sniff(b"\x89PNG\r\n\x1a\nanh") == "image"
    assert sniff(b"MZ\x90\x00exe") == "other"


def test_invoice_source_accepts_image_sources():
    from core.schemas import Invoice
    assert Invoice(source="pdf_scan").source == "pdf_scan" and Invoice(source="image").source == "image"
