"""Demo ledger seeding and the QA smoke question file (Phase 3 Task 6). No LLM."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from agent.mcp_client import READ_TOOL_NAMES
from scripts.gen_invoices import FONT_DIR, generate
from scripts.seed_ledger import seed
from scripts.smoke_qa import fill_params, load_questions

SMOKE = Path(__file__).resolve().parents[1] / "eval" / "qa_smoke.jsonl"
TODAY = date(2026, 12, 14)


@pytest.fixture(scope="module")
def invoices(tmp_path_factory) -> tuple[Path, list[dict]]:
    out = tmp_path_factory.mktemp("synth")
    return out, generate(12, out, seed=7, today=TODAY, bilingual_share=0.0, font_dir=FONT_DIR)


def test_seed_writes_only_ok_invoices_and_is_idempotent(invoices, tmp_path):
    src, labels = invoices
    ok = [r for r in labels if r["fault"] == "ok"]
    assert 0 < len(ok) < len(labels)
    db = tmp_path / "ledger_demo.db"
    first = seed(db, src)
    assert first["written"] == len(ok) and first["skipped"] == len(labels) - len(ok)
    second = seed(db, src)
    assert second["written"] == 0 and second["already"] == len(ok)
    with sqlite3.connect(db) as conn:
        cats = sorted(r[0] for r in conn.execute("SELECT category FROM entries"))
        actors = {r[0] for r in conn.execute("SELECT DISTINCT actor FROM audit_log")}
    assert cats == sorted(r["category"] for r in ok) and actors == {"seed"}


@pytest.mark.parametrize("db", [Path("data/ledger.db"), Path("somewhere/ledger.db")])
def test_seed_refuses_user_ledger(db, invoices):
    with pytest.raises(ValueError, match="sổ thật"):
        seed(db, invoices[0])
    assert not Path("somewhere").exists()


def test_smoke_file_shape():
    rows = load_questions(SMOKE)
    assert len(rows) >= 10
    for r in rows:
        assert r["question"] and set(r["expected_tools"]) <= READ_TOOL_NAMES
    kinds = {r["kind"] for r in rows}
    assert kinds >= {"tong_hop_thoi_gian", "tong_hop_danh_muc", "tra_cuu_ncc", "quy_dinh", "gop", "ngoai_pham_vi", "tu_do"}
    assert all(r["expected_tools"] == [] for r in rows if r["kind"] in ("ngoai_pham_vi", "tu_do"))


def test_smoke_expected_sql_runs(invoices, tmp_path):
    db = tmp_path / "ledger_demo.db"
    seed(db, invoices[0])
    with sqlite3.connect(db) as conn:
        for r in load_questions(SMOKE):
            if r.get("expected_sql"):
                sql, params = fill_params(r["expected_sql"], TODAY)
                conn.execute(sql, params).fetchall()


def test_fill_params_last_month_across_year():
    _, params = fill_params("SELECT :last_month_start, :last_month_end, :month_start", date(2027, 1, 5))
    assert params == {"last_month_start": "2026-12-01", "last_month_end": "2026-12-31", "month_start": "2027-01-01"}


class _RateLimit(Exception):
    status_code = 429


class _FakeSession:
    def __init__(self, steps):
        self.steps, self.asked = list(steps), []

    async def start(self, text, file=None, user="cli"):
        from agent.session import TurnResult

        self.asked.append(text)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return TurnResult(thread_id="t", reply=step, pending=None, outcome="answered", tools_used=[], ms=10)


@pytest.mark.asyncio
async def test_ask_all_keeps_going_after_error_and_stops_on_quota(invoices, tmp_path):
    from scripts.smoke_qa import ask_all

    db = tmp_path / "ledger_demo.db"
    seed(db, invoices[0])
    qs = [{"id": f"q{i}", "question": f"câu {i}", "expected_tools": []} for i in range(4)]
    session, out = _FakeSession([RuntimeError("boom"), "trả lời", _RateLimit("Free usage limit"), "không tới"]), []
    counts = await ask_all(session, qs, db, TODAY, out.append)
    text = "\n".join(out)
    assert session.asked == ["câu 0", "câu 1", "câu 2"]
    assert "[q0]" in text and "LỖI (RuntimeError)" in text and "trả lời" in text
    assert "hết lượt gọi" in text and counts == {"asked": 3, "tools_ok": 1, "sql_ok": 0, "sql_n": 0}
