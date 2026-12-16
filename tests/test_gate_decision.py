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
