"""End-to-end posting eval: samples, cleanliness by today's date, simulated reviewer, judging by ledger rows."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

import eval.e2e as e2e
from agent.session import TurnResult
from scripts.gen_invoices import FONT_DIR, generate


@pytest.fixture(scope="module")
def synth(tmp_path_factory):
    if not (FONT_DIR / "arial.ttf").exists():
        pytest.skip("needs Arial fonts")
    root = tmp_path_factory.mktemp("synth")
    labels = generate(12, root, seed=5, today=date(2026, 12, 13), bilingual_share=0.3, font_dir=FONT_DIR)
    return root, labels


def _label(fault="ok", **inv):
    base = {"seller_tax_id": "9900000011", "buyer_tax_id": "9900000001", "buyer_name": "B", "seller_name": "S",
            "invoice_symbol": "1C26TAA", "invoice_number": "0000123", "invoice_date": "2026-12-10",
            "subtotal": 1000, "vat_amount": 100, "total_amount": 1100,
            "lines": [{"description": "x", "quantity": 1, "unit_price": 1000, "amount": 1000, "vat_rate": 0.1}]}
    return {"id": "INV-1", "fault": fault, "category": "van_chuyen", "generated_on": "2026-12-13",
            "invoice": {**base, **inv}}


def test_build_samples_distinct(synth):
    root, _ = synth
    samples = e2e.build_samples(root, n_xml=4, n_pdf=4)
    assert len(samples) == 8 and len({s["id"] for s in samples}) == 8
    assert [s["kind"] for s in samples].count("pdf") == 4
    assert all(s["path"].exists() and s["command"] in e2e.COMMANDS for s in samples)


def test_is_clean_uses_today():
    label = _label("future_date", invoice_date="2026-12-16")  # in the future on 13/12, not on 20/12
    assert not e2e.is_clean(label, date(2026, 12, 13))
    assert e2e.is_clean(label, date(2026, 12, 20))


def test_judge_clean_written():
    row = {"total_amount": 1100, "subtotal": 1000, "vat_amount": 100, "category": "van_chuyen"}
    j = e2e.judge_turn(_label(), clean=True, paused_review=False, rows=[row])
    assert j == {"task_success": True, "silent_error": False, "category_ok": True}


def test_judge_wrong_amount_fails():
    row = {"total_amount": 1200, "subtotal": 1000, "vat_amount": 200, "category": "dien_nuoc"}
    j = e2e.judge_turn(_label(), clean=True, paused_review=True, rows=[row])
    assert j["task_success"] is False and j["category_ok"] is False


def test_judge_faulty_written_without_review_is_silent():
    row = {"total_amount": 1100, "subtotal": 1000, "vat_amount": 100, "category": "van_chuyen"}
    j = e2e.judge_turn(_label("total_mismatch"), clean=False, paused_review=False, rows=[row])
    assert j["task_success"] is False and j["silent_error"] is True
    assert e2e.judge_turn(_label("total_mismatch"), clean=False, paused_review=True, rows=[])["task_success"]


class FakeSession:
    def __init__(self, turns: list[TurnResult], intent="ghi_chung_tu"):
        self.turns, self.resumed = list(turns), []
        self.app = SimpleNamespace(aget_state=self._state)
        self.intent = intent

    async def start(self, text, file=None, user="cli"):
        return self.turns.pop(0)

    async def resume(self, thread_id, value, user="cli"):
        self.resumed.append(value)
        return self.turns.pop(0)

    async def _state(self, cfg):
        return SimpleNamespace(values={"command": {"intent": self.intent}})


def _turn(pending=None, outcome="written"):
    return TurnResult(thread_id="t", reply=None if pending else "ok", pending=pending, outcome=outcome, ms=5)


REVIEW = {"type": "review", "allowed": ["approve", "edit", "reject"], "reasons": ["over_limit"], "proposal": {}}


@pytest.mark.asyncio
async def test_review_policy_approves_clean_rejects_faulty(monkeypatch, tmp_path):
    clean = {"id": "A", "kind": "xml", "path": tmp_path / "a.xml", "command": "ghi", "label": _label()}
    faulty = {"id": "B", "kind": "xml", "path": tmp_path / "b.xml", "command": "ghi",
              "label": _label("total_mismatch", total_amount=1300)}
    monkeypatch.setattr(e2e, "read_rows", lambda db, label: [])
    s = FakeSession([_turn(REVIEW), _turn(), _turn(REVIEW), _turn(outcome="rejected")])
    records, stopped = await e2e.run_e2e(s, [clean, faulty], tmp_path / "l.db", date(2026, 12, 16))
    assert stopped is None and s.resumed == [{"action": "approve"}, {"action": "reject"}]
    assert [r["paused_review"] for r in records] == [True, True]
    assert records[1]["task_success"] is True and records[0]["task_success"] is False  # nothing in rows


@pytest.mark.asyncio
async def test_clarify_counts_intent_failure(monkeypatch, tmp_path):
    sample = {"id": "A", "kind": "xml", "path": tmp_path / "a.xml", "command": "ghi", "label": _label()}
    monkeypatch.setattr(e2e, "read_rows", lambda db, label: [])
    s = FakeSession([_turn({"type": "clarify", "question": "?"})], intent="ngoai_pham_vi")
    records, _ = await e2e.run_e2e(s, [sample], tmp_path / "l.db", date(2026, 12, 16))
    assert records[0]["clarify"] is True and records[0]["task_success"] is False
    assert e2e.summarize_e2e(records)["all"]["intent_ok"] == 0.0


@pytest.mark.asyncio
async def test_resume_loop_bounded(monkeypatch, tmp_path):
    sample = {"id": "A", "kind": "xml", "path": tmp_path / "a.xml", "command": "ghi", "label": _label()}
    monkeypatch.setattr(e2e, "read_rows", lambda db, label: [])
    s = FakeSession([_turn(REVIEW)] * 10)
    records, _ = await e2e.run_e2e(s, [sample], tmp_path / "l.db", date(2026, 12, 16))
    assert len(s.resumed) == e2e.MAX_RESUMES and records[0]["resumes"] == e2e.MAX_RESUMES


@pytest.mark.asyncio
async def test_e2e_reports_each_record(monkeypatch, tmp_path):
    sample = {"id": "A", "kind": "xml", "path": tmp_path / "a.xml", "command": "ghi", "label": _label()}
    monkeypatch.setattr(e2e, "read_rows", lambda db, label: [])
    seen = []
    await e2e.run_e2e(FakeSession([_turn()]), [sample], tmp_path / "l.db", date(2026, 12, 16), on_record=seen.append)
    assert [r["id"] for r in seen] == ["A"]
