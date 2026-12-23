"""parse_vlm_output: model text -> Invoice, no model needed (spec 5.3)."""

import json

import pytest

from core.errors import DomainError
from core.vlm_invoice import VLM_PROMPT, parse_ngay, parse_vlm_output

BASE = {"seller_name": "Cty Mẫu", "seller_tax_id": "9916613186", "buyer_name": "Bếp Việt", "buyer_tax_id": None,
        "invoice_symbol": "1C26TAB", "invoice_number": "00029962627", "ngay_text": "Ngày 26 tháng 11 năm 2026",
        "subtotal": "2.289.000", "vat_amount": 147930, "total_amount": "2,436,930 đ",
        "lines": [{"description": "Điện", "quantity": 1, "unit_price": "2.289.000", "amount": "2.289.000"}]}


def test_parse_plain_json():
    inv = parse_vlm_output(json.dumps(BASE, ensure_ascii=False), "image")
    assert inv.source == "image" and inv.seller_tax_id == "9916613186" and inv.invoice_number == "00029962627"
    assert inv.invoice_date == "2026-11-26" and (inv.subtotal, inv.vat_amount, inv.total_amount) == (2289000, 147930, 2436930)
    assert inv.lines[0].amount == 2289000 and inv.lines[0].description == "Điện"
    assert inv.field_conf["seller_tax_id"] == 1.0 and inv.field_conf["buyer_tax_id"] == 0.0


def test_parse_fenced_json_with_chatter():
    text = "Đây là kết quả:\n```json\n" + json.dumps(BASE, ensure_ascii=False) + "\n```\nHết."
    assert parse_vlm_output(text, "pdf_scan").source == "pdf_scan"


@pytest.mark.parametrize("raw,want", [
    ("Ngày 26 tháng 11 năm 2026", "2026-11-26"), ("ngày 5 tháng 1 năm 2026", "2026-01-05"),
    ("02 tháng 03 năm 2026", "2026-03-02"),
    ("26/11/2026", "2026-11-26"), ("2026-11-26", "2026-11-26"),
    ("26-11", None), ("tháng 11/2026", None), ("31/02/2026", None), (None, None), ("", None)])
def test_parse_ngay(raw, want):
    assert parse_ngay(raw) == want


def test_money_and_tax_id():
    for v in ("2.289.000 đ", "2,289,000", 2289000):
        assert parse_vlm_output(json.dumps({**BASE, "total_amount": v}), "image").total_amount == 2289000
    assert parse_vlm_output(json.dumps({**BASE, "seller_tax_id": "99 1661 3186"}), "image").seller_tax_id == "9916613186"
    branch = parse_vlm_output(json.dumps({**BASE, "seller_tax_id": "0101234567 - 001"}), "image")
    assert branch.seller_tax_id == "0101234567-001"


@pytest.mark.parametrize("text", [
    "không có json", "{hỏng",
    json.dumps({**BASE, "seller_tax_id": None, "invoice_symbol": None, "invoice_number": None, "total_amount": None})])
def test_unreadable(text):
    with pytest.raises(DomainError) as e:
        parse_vlm_output(text, "image")
    assert e.value.code == "UNREADABLE" and "9916613186" not in str(e.value)


def test_missing_one_key_field_still_parses():
    assert parse_vlm_output(json.dumps({**BASE, "invoice_symbol": None}), "image").invoice_symbol is None


def test_lines_capped_and_optional():
    many = {**BASE, "lines": [{"description": f"h{i}", "amount": 1} for i in range(25)]}
    assert len(parse_vlm_output(json.dumps(many), "image").lines) == 20
    assert parse_vlm_output(json.dumps({k: v for k, v in BASE.items() if k != "lines"}), "image").lines == []


def test_prompt_mentions_rules():
    assert "ngay_text" in VLM_PROMPT and "null" in VLM_PROMPT and "không đoán" in VLM_PROMPT


@pytest.mark.parametrize("key", ["ngay_text", "day_text", "date_text", "invoice_date"])
def test_date_key_aliases(key):
    """Real Qwen2-VL-2B (15/12) renamed ngay_text to invoice_date or day_text."""
    data = {k: v for k, v in BASE.items() if k != "ngay_text"} | {key: "Ngày 26 tháng 11 năm 2026"}
    assert parse_vlm_output(json.dumps(data, ensure_ascii=False), "image").invoice_date == "2026-11-26"


def test_prompt_has_json_skeleton():
    assert '"ngay_text": "<chép nguyên văn dòng ngày lập' in VLM_PROMPT


@pytest.mark.parametrize("raw,want", [("1C26TAB", "1C26TAB"), (" 1c26tab ", "1C26TAB"), ("Ký hiệu: 1C26TAB", "1C26TAB"),
                                      ("VAT INVOICE", None), ("C26THB", None)])
def test_invoice_symbol_must_look_like_a_symbol(raw, want):
    """Real model copied the English title 'VAT INVOICE' as the symbol on bilingual invoices."""
    assert parse_vlm_output(json.dumps({**BASE, "invoice_symbol": raw}, ensure_ascii=False), "image").invoice_symbol == want


def test_prompt_names_seller_block():
    assert "NGƯỜI BÁN" in VLM_PROMPT and "không phải tiêu đề" in VLM_PROMPT


def test_broken_json_falls_back_to_header_fields():
    """Real model (15/12) dropped a closing quote in the last line item: keep the header, drop the lines."""
    text = json.dumps(BASE, ensure_ascii=False)[:-4] + '}]}'
    text = text.replace('"amount": "2.289.000"}]}', '"amount": "2.289.000}]}')
    inv = parse_vlm_output(text, "image")
    assert inv.seller_tax_id == "9916613186" and inv.total_amount == 2436930 and inv.invoice_date == "2026-11-26"
    assert inv.lines == []


# ---------------------------------------------------------------- final review findings


@pytest.mark.parametrize("lines", [{"description": "a"}, 5, "x"])
def test_lines_wrong_type_is_ignored(lines):
    assert parse_vlm_output(json.dumps({**BASE, "lines": lines}), "image").lines == []


def test_broken_json_unquoted_dotted_money():
    text = json.dumps({k: v for k, v in BASE.items() if k != "lines"}, ensure_ascii=False)
    text = text.replace('"total_amount": "2,436,930 đ"', '"total_amount": 2.436.930') + ' "lines": [{"x": }'
    text = text.replace("}", ",", 1)
    assert parse_vlm_output(text, "image").total_amount == 2436930


@pytest.mark.parametrize("raw,want", [("1.234,50", 1234), ("2.289.000,00", 2289000), ("-500", -500),
                                      (-1.5, -1), ("2.289.000", 2289000), ("2,289,000", 2289000)])
def test_money_decimals_and_sign(raw, want):
    assert parse_vlm_output(json.dumps({**BASE, "total_amount": raw}), "image").total_amount == want


@pytest.mark.parametrize("raw", ["<mã số thuế của NGƯỜI BÁN>", "null", "N/A", "12345"])
def test_placeholder_or_bad_tax_id_is_none(raw):
    inv = parse_vlm_output(json.dumps({**BASE, "seller_tax_id": raw}, ensure_ascii=False), "image")
    assert inv.seller_tax_id is None and inv.field_conf["seller_tax_id"] == 0.0


def test_placeholder_name_is_none():
    inv = parse_vlm_output(json.dumps({**BASE, "seller_name": "<tên đơn vị bán hàng>"}, ensure_ascii=False), "image")
    assert inv.seller_name is None


@pytest.mark.parametrize("raw,shop", [({"buyer_tax_id": "9916613186"}, ""), ({}, "9916613186")])
def test_seller_tax_id_copied_from_buyer_or_shop_is_cleared(raw, shop):
    inv = parse_vlm_output(json.dumps({**BASE, **raw}), "image", shop)
    assert inv.seller_tax_id is None and inv.field_conf["seller_tax_id"] == 0.0
    assert inv.buyer_tax_id == raw.get("buyer_tax_id")  # buyer MST is kept


def test_buyer_name_copied_from_seller_is_cleared():
    inv = parse_vlm_output(json.dumps({**BASE, "buyer_name": "Cty mẫu "}, ensure_ascii=False), "image")
    assert inv.buyer_name is None and inv.seller_name == "Cty Mẫu"


def test_line_amount_equal_to_unit_price_is_cleared():
    lines = [{"description": "Sửa máy in", "quantity": 20, "unit_price": "1.129.000", "amount": "1.129.000"},
             {"description": "Điện", "quantity": 1, "unit_price": "2.289.000", "amount": "2.289.000"}]
    inv = parse_vlm_output(json.dumps(dict(BASE, lines=lines), ensure_ascii=False), "image")
    assert [l.amount for l in inv.lines] == [None, 2289000]


@pytest.mark.parametrize("name", ["Người mua hàng", "người mua", "NGƯỜI BÁN HÀNG"])
def test_signature_label_is_not_a_name(name):
    inv = parse_vlm_output(json.dumps({**BASE, "buyer_name": name}, ensure_ascii=False), "image")
    assert inv.buyer_name is None
