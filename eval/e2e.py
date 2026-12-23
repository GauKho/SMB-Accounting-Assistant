"""End-to-end posting turns through the real agent, judged by the ledger's final state.

A simulated reviewer answers every review pause: approve when the invoice is clean, reject when it has a fault.
"Clean" is recomputed with today's date (labels were made on generated_on; a future_date may have passed).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

from agent.session import is_quota_error
from config import Settings
from core.accounting_rules import validate
from core.schemas import Invoice
from scripts.gen_invoices import SHOP_TAX_ID

COMMANDS = (
    "ghi hóa đơn này vào sổ",
    "Ghi sổ giúp tôi hóa đơn đính kèm",
    "nhập hóa đơn này",
    "lưu hóa đơn này vào sổ chi phí",
    "hạch toán hóa đơn này giúp mình",
    "Ghi lại khoản chi trong hóa đơn này",
    "thêm hóa đơn này vào sổ nhé",
    "ghi chứng từ này",
    "vào sổ hóa đơn mua hàng này",
    "Bạn ghi giúp hóa đơn này vào sổ kế toán",
)
MAX_RESUMES = 3
RULE_SETTINGS = Settings(_env_file=None, shop_tax_id=SHOP_TAX_ID)


def build_samples(root: Path, n_xml: int = 50, n_pdf: int = 50) -> list[dict]:
    """Distinct invoices: the first n_xml labels as XML, the next n_pdf as PDF; commands rotate."""
    labels = [json.loads(l) for l in (root / "labels.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    if n_xml + n_pdf > len(labels):
        raise ValueError(f"only {len(labels)} labelled invoices")
    picks = [("xml", l) for l in labels[:n_xml]] + [("pdf", l) for l in labels[n_xml:n_xml + n_pdf]]
    return [{"id": l["id"], "kind": k, "path": root / k / f"{l['id']}.{k}", "command": COMMANDS[i % len(COMMANDS)],
             "label": l} for i, (k, l) in enumerate(picks)]


def is_clean(label: dict, today: date) -> bool:
    checks = validate(Invoice.model_validate(label["invoice"]), today=today, settings=RULE_SETTINGS)
    return not any(c.failed for c in checks)


def judge_turn(label: dict, clean: bool, paused_review: bool, rows: list[dict]) -> dict:
    inv = label["invoice"]
    if clean:
        ok = len(rows) == 1 and all(rows[0][k] == inv[k] for k in ("total_amount", "subtotal", "vat_amount"))
        return {"task_success": ok, "silent_error": False,
                "category_ok": (rows[0]["category"] == label["category"]) if rows else None}
    return {"task_success": not rows, "silent_error": bool(rows) and not paused_review,
            "category_ok": (rows[0]["category"] == label["category"]) if rows else None}


def read_rows(db: Path, label: dict) -> list[dict]:
    inv = label["invoice"]
    if not db.exists():
        return []
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT e.total_amount, e.subtotal, e.vat_amount, e.category FROM entries e JOIN invoices i "
            "ON i.id = e.invoice_id WHERE i.invoice_symbol = ? AND ltrim(i.invoice_number, '0') = ltrim(?, '0')",
            (inv["invoice_symbol"], inv["invoice_number"])).fetchall()
    return [dict(r) for r in rows]


def _intent(values: dict) -> str | None:
    cmd = values.get("command")
    return cmd.get("intent") if isinstance(cmd, dict) else getattr(cmd, "intent", None)


async def run_e2e(session, samples: list[dict], db: Path, today: date,
                  on_record=None) -> tuple[list[dict], str | None]:
    records = []
    for sample in samples:
        label = sample["label"]
        clean = is_clean(label, today)
        rec = {"id": sample["id"], "kind": sample["kind"], "command": sample["command"], "clean": clean,
               "intent": None, "paused_review": False, "clarify": False, "resumes": 0, "outcome": None,
               "error": None, "ms": 0}
        try:
            r = await session.start(sample["command"], file=sample["path"], user="eval_e2e")
            rec["ms"] += r.ms
            values = (await session.app.aget_state({"configurable": {"thread_id": r.thread_id}})).values
            rec["intent"] = _intent(values)
            while r.pending and rec["resumes"] < MAX_RESUMES:
                if r.pending.get("type") != "review":
                    rec["clarify"] = True
                    break
                rec["paused_review"] = True
                rec["resumes"] += 1
                r = await session.resume(r.thread_id, {"action": "approve" if clean else "reject"}, user="eval_e2e")
                rec["ms"] += r.ms
            rec["outcome"] = r.outcome
        except Exception as e:
            if is_quota_error(e):
                return records, "quota"
            rec["error"] = type(e).__name__
        rows = read_rows(db, label)
        rec["entries"] = len(rows)
        rec.update(judge_turn(label, clean, rec["paused_review"], rows))
        records.append(rec)
        if on_record:
            on_record(rec)
    return records, None


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def summarize_e2e(records: list[dict]) -> dict:
    out = {}
    groups = {"all": records, **{k: [r for r in records if r["kind"] == k] for k in dict.fromkeys(r["kind"] for r in records)}}
    for name, rs in groups.items():
        ms = sorted(r["ms"] for r in rs)
        cat = [r["category_ok"] for r in rs if r["category_ok"] is not None]
        out[name] = {
            "n": len(rs),
            "clean": sum(r["clean"] for r in rs),
            "intent_ok": _mean([float(r["intent"] == "ghi_chung_tu" and not r["clarify"]) for r in rs]),
            "task_success": _mean([float(r["task_success"]) for r in rs]),
            "silent_error": _mean([float(r["silent_error"]) for r in rs]),
            "review_rate": _mean([float(r["paused_review"]) for r in rs]),
            "category_acc": _mean([float(c) for c in cat]),
            "errors": sum(r["error"] is not None for r in rs),
            "ms_mean": _mean(ms),
            "ms_p95": ms[min(len(ms) - 1, int(0.95 * len(ms)))] if ms else None,
        }
    return out
