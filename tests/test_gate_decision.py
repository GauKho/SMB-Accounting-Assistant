"""gate_decision: the write gate without an LLM, shared by Nodes.gate and the offline eval."""

from __future__ import annotations

from agent.nodes import gate_decision
from config import Settings
from core.schemas import HEADER_FIELDS, CheckResult, Invoice

SETTINGS = Settings(_env_file=None)


def _invoice(**kw) -> Invoice:
    base = dict(total_amount=1_000_000, source="xml", field_conf={f: 1.0 for f in HEADER_FIELDS})
    return Invoice(**{**base, **kw})


def _check(code: str, failed: bool = True, severity: str = "review") -> CheckResult:
    return CheckResult(code=code, failed=failed, severity=severity)


def test_clean_invoice_auto():
    checks = [_check("TOTAL_MATCH", failed=False)]
    assert gate_decision(_invoice(), checks, 1.0, SETTINGS) == ("auto", [])


def test_fatal_rule_rejects():
    checks = [_check("TOTAL_UNREADABLE", severity="reject"), _check("TOTAL_MATCH")]
    assert gate_decision(_invoice(), checks, 1.0, SETTINGS) == ("reject", ["TOTAL_UNREADABLE"])


def test_reasons_order():
    inv = _invoice(field_conf={}, total_amount=9_000_000, source="image")
    decision, reasons = gate_decision(inv, [_check("TOTAL_MATCH")], 0.1, SETTINGS)
    assert decision == "review"
    assert reasons[0] == "TOTAL_MATCH"
    assert "low_conf:seller_tax_id" in reasons
    assert reasons[-3:] == ["low_conf:category", "over_limit", "source:image"]


FULL = dict(seller_name="A", seller_tax_id="0100000001", invoice_symbol="1C26TAA", invoice_date="2026-12-01",
            subtotal=1, vat_amount=0)


def test_explain_reasons_one_sentence():
    from agent.nodes import explain_reasons
    text = explain_reasons(["REQUIRED_FIELDS", "low_conf:invoice_number", "low_conf:category", "over_limit"],
                           _invoice(invoice_number=None, **FULL), 20_000_000)
    assert text == ("Cần bạn kiểm tra vì thiếu số hóa đơn, dòng hàng; tổng tiền vượt hạn mức tự ghi sổ "
                    "20.000.000 ₫; chưa chắc đã đọc đúng số hóa đơn, danh mục.")
    retail = _invoice(doc_type="ban_le", seller_name=None, invoice_date="2026-12-01")
    assert explain_reasons(["REQUIRED_FIELDS"], retail, 1) == "Cần bạn kiểm tra vì thiếu tên người bán."
    assert "REQUIRED_FIELDS" not in text and "low_conf" not in text
    assert explain_reasons([], None, 1) == "" and "XYZ" in explain_reasons(["XYZ"], None, 1)


def test_review_card_uses_labels():
    from agent.session import describe_pending
    p = {"type": "review", "proposal": {"seller_name": "Cty A", "total_amount": 870000}, "reasons": [],
         "category": None}
    lines = describe_pending(p)
    assert "  Tên người bán: Cty A" in lines and "  Tổng tiền: 870.000 ₫" in lines
