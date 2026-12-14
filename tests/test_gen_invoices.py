"""Synthetic invoice generator: amounts in words, labels consistent with files and rules."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import defusedxml.ElementTree as ET
import pdfplumber
import pytest

from config import Settings
from core.accounting_rules import validate
from core.einvoice import parse_einvoice_xml, parse_pdf_text

from scripts.gen_invoices import FONT_DIR, SHOP_TAX_ID, doc_so, generate


@pytest.mark.parametrize("n, words", [
    (0, "Không đồng"),
    (10, "Mười đồng"),
    (15, "Mười lăm đồng"),
    (21, "Hai mươi mốt đồng"),
    (25, "Hai mươi lăm đồng"),
    (105, "Một trăm linh năm đồng"),
    (6_844, "Sáu nghìn tám trăm bốn mươi bốn đồng"),
    (33_000_000, "Ba mươi ba triệu đồng"),
    (1_005_000, "Một triệu không trăm linh năm nghìn đồng"),
    (1_000_001, "Một triệu không trăm linh một đồng"),
    (2_500_000_000, "Hai tỷ năm trăm triệu đồng"),
])
def test_doc_so(n, words):
    assert doc_so(n) == words


def test_doc_so_rejects_negative():
    with pytest.raises(ValueError):
        doc_so(-1)


@pytest.mark.skipif(not (FONT_DIR / "arial.ttf").exists(), reason="needs Windows Arial fonts")
def test_generate_files_match_labels(tmp_path):
    today = date(2026, 12, 13)
    labels = generate(200, tmp_path, seed=0, today=today, bilingual_share=0.5, font_dir=FONT_DIR)
    rows = [json.loads(x) for x in (tmp_path / "labels.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows == json.loads(json.dumps(labels, ensure_ascii=False))
    faults = {r["fault"] for r in rows}
    assert "ok" in faults and len(faults) >= 4
    for r in rows:
        inv = r["invoice"]
        assert min(inv["subtotal"], inv["vat_amount"], inv["total_amount"]) >= 0
        assert all(l["amount"] > 0 for l in inv["lines"])
        assert inv["seller_tax_id"] is None or inv["seller_tax_id"].startswith("99")  # fake range
        if r["fault"] == "ok":
            assert r["expected_failed"] == []
            assert inv["total_amount"] == inv["subtotal"] + inv["vat_amount"]
        expected_code = {"total_mismatch": "TOTAL_MATCH", "vat_mismatch": "VAT_MATCH", "line_amount": "LINE_AMOUNT",
                         "bad_tax_id": "TAX_ID_FORMAT", "bad_vat_rate": "VAT_RATE_VALID", "old_date": "DATE_RANGE",
                         "future_date": "DATE_RANGE", "missing_seller_tax_id": "REQUIRED_FIELDS"}.get(r["fault"])
        if expected_code:
            assert expected_code in r["expected_failed"], r
        root = ET.fromstring((tmp_path / "xml" / f"{r['id']}.xml").read_bytes())
        assert root.findtext(".//TToan/TgTTTBSo") == str(inv["total_amount"])
        assert len(root.findall(".//DSHHDVu/HHDVu")) == len(inv["lines"])
    first = rows[0]
    with pdfplumber.open(tmp_path / "pdf" / f"{first['id']}.pdf") as pdf:
        text = pdf.pages[0].extract_text()
    assert first["invoice"]["seller_name"].casefold() in text.casefold() and "dữ liệu giả" in text
    assert f"{first['invoice']['total_amount']:,}".replace(",", ".") in text


HEADER = ("seller_name", "seller_tax_id", "buyer_name", "buyer_tax_id", "invoice_symbol", "invoice_number", "invoice_date",
          "subtotal", "vat_amount", "total_amount")
LINE = ("description", "quantity", "unit_price", "amount", "vat_rate", "vat_label")


@pytest.mark.skipif(not (FONT_DIR / "arial.ttf").exists(), reason="needs Windows Arial fonts")
@pytest.mark.parametrize("kind", ["xml", "pdf"])
def test_parsers_read_generated_invoices(tmp_path, kind):
    """Both readers recover every header field and line, and the rules see exactly the planted errors."""
    today = date(2026, 12, 13)
    rows = generate(200, tmp_path, seed=0, today=today, bilingual_share=0.3, font_dir=FONT_DIR)
    assert {r["pdf_style"] for r in rows} == {"header_signed", "header_only", "labelled"}
    settings = Settings(_env_file=None, shop_tax_id=SHOP_TAX_ID)
    for r in rows:
        data = (tmp_path / kind / f"{r['id']}.{kind}").read_bytes()
        inv = parse_einvoice_xml(data) if kind == "xml" else parse_pdf_text(data, max_pages=5)
        truth = r["invoice"]
        got = inv.model_dump()
        for f in HEADER:
            want, have = truth[f], got[f]
            if f == "seller_name" and kind == "pdf" and r["pdf_style"] == "header_only":
                want, have = want.casefold(), (have or "").casefold()  # printed in capitals
            assert have == want, (r["id"], r["pdf_style"], f, have, want)
        assert [{k: l[k] for k in LINE} for l in got["lines"]] == [{k: l[k] for k in LINE} for l in truth["lines"]], r["id"]
        failed = sorted(c.code for c in validate(inv, today=today, settings=settings) if c.failed)
        assert failed == r["expected_failed"], (r["id"], r["fault"], failed)


@pytest.mark.skipif(not (FONT_DIR / "arial.ttf").exists(), reason="needs Windows Arial fonts")
def test_buyer_faults_are_labelled(tmp_path):
    rows = generate(60, tmp_path, seed=2, today=date(2026, 12, 13), bilingual_share=0.5, font_dir=FONT_DIR)  # seed 2 yields both buyer faults
    by_fault = {r["fault"]: r for r in rows}
    assert by_fault["missing_buyer_tax_id"]["expected_failed"] == ["BUYER_INFO"]
    assert by_fault["wrong_buyer_tax_id"]["expected_failed"] == ["BUYER_INFO"]
    assert all(r["invoice"]["buyer_tax_id"] == SHOP_TAX_ID for r in rows if r["fault"] == "ok")
    missing = by_fault["missing_buyer_tax_id"]["id"]
    assert "<MST>" not in (tmp_path / "xml" / f"{missing}.xml").read_text(encoding="utf-8").split("<NMua>")[1].split("</NMua>")[0]
