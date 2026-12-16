"""Offline invoice eval: extraction vs labels, A.4 rules vs expected_failed, write gate per mode.

No LLM: the gate gets category_conf=1.0, so `low_conf:category` is never measured here.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from agent.nodes import gate_decision
from config import Settings
from core.accounting_rules import validate
from core.errors import DomainError
from core.schemas import Invoice
from scripts.gen_invoices import SHOP_TAX_ID
from servers.invoice import extract_from_bytes

COMPARED_FIELDS = ("seller_tax_id", "buyer_tax_id", "invoice_symbol", "invoice_number", "invoice_date",
                   "subtotal", "vat_amount", "total_amount")
GATE_MODES = ("G0_no_hitl", "G2_rules", "G_default")
SOURCE_OF_KIND = {"xml": "xml", "pdf": "pdf", "jpg": "jpg"}

# Same settings the generator used to compute expected_failed.
SETTINGS = Settings(_env_file=None, shop_tax_id=SHOP_TAX_ID)


class _NoReader:
    def read(self, image, prompt):
        raise DomainError("VLM_NEEDED", "file needs the VLM; run with --images")


def _same(got, want) -> bool:
    if isinstance(got, str) and isinstance(want, str):
        return got.strip() == want.strip()
    return got == want


def _record(label: dict, kind: str, error: str | None, fields: dict, rules_got: list[str],
            decisions: dict) -> dict:
    return {"id": label["id"], "source": kind, "fault": label["fault"], "error": error, "fields": fields,
            "rules_expected": label["expected_failed"], "rules_got": rules_got, "decisions": decisions,
            "wrong": label["fault"] != "ok" or not all(fields.values())}


def eval_invoice(label: dict, path: Path, reader=None, kind: str | None = None) -> dict:
    kind = kind or path.suffix.lstrip(".")
    try:
        if not path.exists():
            raise DomainError("MISSING_FILE", str(path))
        out = extract_from_bytes(path.read_bytes(), SETTINGS, reader or _NoReader())
    except DomainError as e:
        return _record(label, kind, e.code, {f: False for f in COMPARED_FIELDS}, [],
                       {m: "reject" for m in GATE_MODES})
    invoice = Invoice.model_validate(out["invoice"])
    truth = label["invoice"]
    fields = {f: _same(getattr(invoice, f), truth.get(f)) for f in COMPARED_FIELDS}
    checks = validate(invoice, today=date.fromisoformat(label["generated_on"]), settings=SETTINGS)
    failed = [c for c in checks if c.failed]
    fatal = any(c.severity == "reject" for c in failed)
    decisions = {
        "G0_no_hitl": "auto",
        "G2_rules": "reject" if fatal else ("review" if failed else "auto"),
        "G_default": gate_decision(invoice, checks, 1.0, SETTINGS)[0],
    }
    return _record(label, kind, None, fields, sorted(c.code for c in failed), decisions)


def run_invoices(root: Path, kinds: list[str], reader=None) -> list[dict]:
    labels = [json.loads(l) for l in (root / "labels.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    return [eval_invoice(l, root / k / f"{l['id']}.{k}", reader, kind=k) for k in kinds for l in labels]


def _ratio(num: int, den: int) -> float | None:
    return num / den if den else None


def summarize_invoices(records: list[dict]) -> dict:
    out: dict = {}
    for kind in dict.fromkeys(r["source"] for r in records):
        rs = [r for r in records if r["source"] == kind]
        ok = [r for r in rs if r["error"] is None]
        codes = sorted({c for r in rs for c in r["rules_expected"] + r["rules_got"]})
        rules = {}
        for code in codes:
            tp = sum(code in r["rules_got"] and code in r["rules_expected"] for r in ok)
            rules[code] = {"precision": _ratio(tp, sum(code in r["rules_got"] for r in ok)),
                           "recall": _ratio(tp, sum(code in r["rules_expected"] for r in ok))}
        out[kind] = {
            "n": len(rs),
            "errors": {e: sum(r["error"] == e for r in rs) for e in sorted({r["error"] for r in rs} - {None})},
            "field_acc": {f: _ratio(sum(r["fields"][f] for r in rs), len(rs)) for f in COMPARED_FIELDS},
            "invoice_exact": _ratio(sum(all(r["fields"].values()) for r in rs), len(rs)),
            "rules": rules,
            "gate": {m: {"silent_error_rate": _ratio(sum(r["wrong"] and r["decisions"][m] == "auto" for r in rs), len(rs)),
                         "review_rate": _ratio(sum(r["decisions"][m] != "auto" for r in rs), len(rs))}
                     for m in GATE_MODES},
        }
    return out
