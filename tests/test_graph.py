"""Ledger graph (Task 7): tools are in-process fakes over the real core/ code, brain is scripted."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agent.graph import build_graph
from agent.state import ParsedCommand, ToolFailure
from config import Settings
from core.accounting_rules import validate
from core.db import connect, ensure_schema
from core.einvoice import parse_einvoice_xml
from core.errors import DomainError
from core.ledger import Ledger
from core import report_db
from core.periods import DateRange
from core.schemas import Invoice
from tests.fake_brain import FakeBrain

FIX = Path(__file__).resolve().parent / "fixtures" / "einvoice"
TODAY = date(2026, 12, 13)
pytestmark = pytest.mark.asyncio


class FakeTools:
    """Same contracts as invoice-mcp / ledger-mcp, run in-process; records every call."""

    def __init__(self, db_path: Path, settings: Settings):
        self.settings = settings
        conn = connect(db_path)
        ensure_schema(conn)
        self.ledger = Ledger(conn, today=lambda: TODAY, settings=settings)
        self.report_settings = settings.model_copy(update={"database_path": Path(db_path)})
        self.files: dict[str, bytes] = {}
        self.calls: list[tuple[str, dict]] = []
        self.vlm_error: str | None = None

    def add_file(self, name: str, suffix: str = ".xml") -> str:
        """suffix ".jpg": same fake XML content, returned as if read from a photo (source="image")."""
        data = (FIX / name).read_bytes()
        uri = f"local:{hashlib.sha256(data).hexdigest()}{suffix}"
        self.files[uri] = data
        return uri

    def count(self, name: str) -> int:
        return sum(1 for n, _ in self.calls if n == name)

    async def __call__(self, name: str, args: dict):
        self.calls.append((name, args))
        try:
            if name == "extract_invoice":
                data = self.files[args["file_uri"]]
                inv = parse_einvoice_xml(data)
                inv.sha256 = hashlib.sha256(data).hexdigest()
                if args["file_uri"].endswith(".jpg"):
                    if self.vlm_error:
                        raise DomainError(self.vlm_error, "fake")
                    inv.source = "image"
                    inv.field_conf = {f: 1.0 for f in inv.field_conf} or inv.field_conf
                return {"invoice": inv.model_dump(), "meta": {"source": inv.source or "xml", "n_items": len(inv.lines)}}
            if name == "validate_invoice":
                inv = Invoice.model_validate(args["invoice"])
                return [c.model_dump() for c in validate(inv, today=TODAY, settings=self.settings)]
            if name == "list_categories":
                return self.ledger.categories()
            if name == "run_report":
                return report_db.run_report(self.report_settings, args["sql"])
            if name == "report_schema":
                return report_db.report_schema(self.report_settings)
            if name == "list_entries":
                return self.ledger.list_entries(**args)
            if name == "add_entry":
                return self.ledger.add_entry(Invoice.model_validate(args["invoice"]), args["category"],
                                             args["idempotency_key"], args["actor"], args.get("reasons", []))
            if name == "update_entry":
                return self.ledger.update_entry(args["entry_id"], args["patch"], args["expected_version"],
                                                args["idempotency_key"], args["actor"])
        except DomainError as e:
            raise ToolFailure(e.code, str(e)) from e
        raise AssertionError(f"unknown tool {name}")


GHI = ParsedCommand(intent="ghi_chung_tu", confidence=0.95)


def _settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))

    def make(commands, *, settings=None, **brain_kw):
        s = settings or _settings()
        tools = FakeTools(tmp_path / "ledger.db", s)
        brain = FakeBrain(commands, **brain_kw)
        app = build_graph(tools, brain, s, InMemorySaver())
        return app, tools, brain

    return make


async def _start(app, uri, text="ghi hóa đơn này", tid="t1"):
    cfg = {"configurable": {"thread_id": tid}}
    out = await app.ainvoke({"thread_id": tid, "text": text, "file_uri": uri}, cfg)
    return out, cfg


def _pending(out) -> dict | None:
    intr = out.get("__interrupt__")
    return intr[0].value if intr else None


def _entries(tools) -> list:
    return tools.ledger.conn.execute("SELECT subtotal, vat_amount, total_amount, total_mismatch, category, version FROM entries").fetchall()


HIGH_LIMIT = dict(auto_limit_vnd=100_000_000)


async def test_clean_invoice_auto_writes_once(env):
    app, tools, _ = env([GHI], settings=_settings(**HIGH_LIMIT))
    out, _ = await _start(app, tools.add_file("valid.xml"))
    assert _pending(out) is None
    assert out["outcome"] == "written" and "bút toán #1" in out["reply"]
    assert len(_entries(tools)) == 1 and tools.count("add_entry") == 1


async def test_over_limit_goes_to_review(env):
    app, tools, _ = env([GHI])  # default limit 5_000_000 < 33_000_000
    out, _ = await _start(app, tools.add_file("valid.xml"))
    assert _pending(out)["reasons"] == ["over_limit"]
    assert tools.count("add_entry") == 0


async def test_mismatch_interrupts_then_approve_writes(env):
    app, tools, _ = env([GHI], settings=_settings(**HIGH_LIMIT))
    out, cfg = await _start(app, tools.add_file("total_mismatch.xml"))
    p = _pending(out)
    assert p["type"] == "review" and "TOTAL_MATCH" in p["reasons"] and p["allowed"] == ["approve", "edit", "reject"]
    assert tools.count("add_entry") == 0
    out = await app.ainvoke(Command(resume={"action": "approve"}), cfg)
    rows = _entries(tools)
    assert len(rows) == 1 and rows[0][2] == 99_999_000 and rows[0][3] == 1  # stored as on invoice, flagged
    assert "lệch tổng" in out["reply"]


async def test_mismatch_reject_writes_nothing(env):
    app, tools, _ = env([GHI], settings=_settings(**HIGH_LIMIT))
    out, cfg = await _start(app, tools.add_file("total_mismatch.xml"))
    out = await app.ainvoke(Command(resume={"action": "reject"}), cfg)
    assert _entries(tools) == [] and out["reply"].startswith("Đã bỏ qua")


async def test_mismatch_edit_revalidates_then_writes(env):
    app, tools, brain = env([GHI], settings=_settings(**HIGH_LIMIT))
    out, cfg = await _start(app, tools.add_file("total_mismatch.xml"))
    out = await app.ainvoke(Command(resume={"action": "edit", "fields": {"total_amount": "33.000.000"}}), cfg)
    assert _pending(out) is None and out["decision"] == "auto"  # TOTAL_MATCH passes now -> auto
    rows = _entries(tools)
    assert len(rows) == 1 and rows[0][2] == 33_000_000 and rows[0][3] == 0
    assert tools.count("validate_invoice") == 2 and brain.classify_calls == 1


async def test_edit_category_skips_classify(env):
    app, tools, brain = env([GHI], conf=0.5, settings=_settings(**HIGH_LIMIT))
    out, cfg = await _start(app, tools.add_file("valid.xml"))
    assert "low_conf:category" in _pending(out)["reasons"]
    out = await app.ainvoke(Command(resume={"action": "edit", "fields": {"category": "van_chuyen"}}), cfg)
    assert brain.classify_calls == 1
    assert _entries(tools)[0][4] == "van_chuyen"


async def test_edit_unknown_field_writes_nothing(env):
    app, tools, _ = env([GHI])
    out, cfg = await _start(app, tools.add_file("valid.xml"))
    out = await app.ainvoke(Command(resume={"action": "edit", "fields": {"seller_address": "x"}}), cfg)
    assert out["outcome"] == "error:BAD_EDIT_FIELD" and _entries(tools) == []


async def test_edit_bad_money_value_ends_turn_cleanly(env):
    app, tools, _ = env([GHI])
    out, cfg = await _start(app, tools.add_file("valid.xml"))
    out = await app.ainvoke(Command(resume={"action": "edit", "fields": {"total_amount": "33,000,000"}}), cfg)
    assert out["outcome"] == "error:BAD_EDIT_VALUE" and _entries(tools) == []


async def test_edit_rounds_limit(env):
    app, tools, _ = env([GHI], settings=_settings(max_edit=1))
    out, cfg = await _start(app, tools.add_file("valid.xml"))  # over_limit keeps it in review
    for _ in range(2):
        out = await app.ainvoke(Command(resume={"action": "edit", "fields": {"seller_name": "Cty X"}}), cfg)
    assert _pending(out) is None and "quá 1 lần" in out["reply"] and _entries(tools) == []


async def test_duplicate_detected_before_gate(env):
    app, tools, _ = env([GHI, GHI], settings=_settings(**HIGH_LIMIT))
    uri = tools.add_file("valid.xml")
    await _start(app, uri, tid="a")
    out, _ = await _start(app, uri, tid="b")
    assert out["outcome"] == "duplicate" and _pending(out) is None
    assert tools.count("add_entry") == 1 and len(_entries(tools)) == 1


async def test_same_invoice_different_file_is_duplicate(env):
    app, tools, _ = env([GHI, GHI], settings=_settings(**HIGH_LIMIT))
    await _start(app, tools.add_file("valid.xml"), tid="a")
    out, _ = await _start(app, tools.add_file("duplicate_of_valid.xml"), tid="b")  # same MST/symbol/number
    assert out["duplicate_of"] == 1 and tools.count("add_entry") == 1


async def test_edit_that_fills_tax_id_finds_duplicate(env):
    app, tools, _ = env([GHI, GHI], settings=_settings(**HIGH_LIMIT))
    await _start(app, tools.add_file("valid.xml"), tid="a")
    out, cfg = await _start(app, tools.add_file("missing_tax_id.xml"), tid="b")  # same symbol/number, no seller MST
    assert _pending(out)["type"] == "review"
    out = await app.ainvoke(Command(resume={"action": "edit", "fields": {"seller_tax_id": "0101234567"}}), cfg)
    assert out["duplicate_of"] == 1 and tools.count("add_entry") == 1


async def test_classify_outside_list_forces_review(env):
    app, tools, _ = env([GHI], category="ghi_vao_muc_bi_mat", conf=0.99, settings=_settings(**HIGH_LIMIT))
    out, _ = await _start(app, tools.add_file("valid.xml"))
    assert "low_conf:category" in _pending(out)["reasons"] and tools.count("add_entry") == 0


async def test_missing_key_field_reviews_and_approve_is_refused(env):
    app, tools, _ = env([GHI], settings=_settings(**HIGH_LIMIT))
    out, cfg = await _start(app, tools.add_file("missing_tax_id.xml"))
    assert "REQUIRED_FIELDS" in _pending(out)["reasons"]
    out = await app.ainvoke(Command(resume={"action": "approve"}), cfg)
    assert out["outcome"] == "error:INVALID_INVOICE" and _entries(tools) == []


async def test_low_conf_intent_clarifies_then_resumes(env):
    vague = ParsedCommand(intent="ghi_chung_tu", confidence=0.3)
    app, tools, _ = env([vague, GHI], settings=_settings(**HIGH_LIMIT))
    out, cfg = await _start(app, tools.add_file("valid.xml"), text="cái này")
    assert _pending(out)["type"] == "clarify"
    out = await app.ainvoke(Command(resume={"text": "ghi hóa đơn này"}), cfg)
    assert out["outcome"] == "written" and out["clarify_count"] == 1


async def test_clarify_limit_cancels(env):
    vague = ParsedCommand(intent="ghi_chung_tu", ambiguous=True, confidence=0.9)
    app, tools, _ = env([vague, vague, vague])
    out, cfg = await _start(app, tools.add_file("valid.xml"))
    for _ in range(2):
        out = await app.ainvoke(Command(resume={"text": "?"}), cfg)
    assert _pending(out) is None and out["outcome"] == "cancelled" and _entries(tools) == []


async def _seed_entry(env_make):
    app, tools, _ = env_make([GHI], settings=_settings(**HIGH_LIMIT))
    await _start(app, tools.add_file("valid.xml"), tid="seed")
    return tools


async def test_update_flow_one_match_review_then_update(env):
    tools = await _seed_entry(env)
    sua = ParsedCommand(intent="sua_ban_ghi", slots={"invoice_number": "0000123"},
                        patch={"category": "van_chuyen"}, confidence=0.9)
    app = build_graph(tools, FakeBrain([sua]), tools.settings, InMemorySaver())
    out, cfg = await _start(app, None, text="đổi danh mục hóa đơn 0000123 sang vận chuyển", tid="u")
    p = _pending(out)
    assert p["allowed"] == ["approve", "reject"] and p["proposal"]["patch"] == {"category": "van_chuyen"}
    out = await app.ainvoke(Command(resume={"action": "approve"}), cfg)
    assert out["outcome"] == "updated"
    assert _entries(tools)[0][4:] == ("van_chuyen", 2)
    assert tools.ledger.conn.execute("SELECT count(*) FROM audit_log WHERE action='update'").fetchone()[0] == 1


@pytest.mark.parametrize("slots", [{"invoice_number": "999"}, {"seller_tax_id": "0101234567"}])
async def test_update_flow_zero_or_many_matches_clarifies(env, slots):
    tools = await _seed_entry(env)
    inv = parse_einvoice_xml((FIX / "valid.xml").read_bytes()).model_copy(update={"invoice_number": "0000124"})
    tools.ledger.add_entry(inv, "van_chuyen", "seed-2", "test", [])  # second entry, same seller
    sua = ParsedCommand(intent="sua_ban_ghi", slots=slots, patch={"category": "dien_nuoc"}, confidence=0.9)
    app = build_graph(tools, FakeBrain([sua]), tools.settings, InMemorySaver())
    out, _ = await _start(app, None, text="sửa bút toán", tid="u")
    assert _pending(out)["type"] == "clarify" and tools.count("update_entry") == 0


async def test_update_amount_patch_refused(env):
    tools = await _seed_entry(env)
    sua = ParsedCommand(intent="sua_ban_ghi", slots={"invoice_number": "0000123"},
                        patch={"total_amount": 1}, confidence=0.9)
    app = build_graph(tools, FakeBrain([sua]), tools.settings, InMemorySaver())
    out, _ = await _start(app, None, text="sửa số tiền", tid="u")
    assert out["outcome"] == "error:INVALID_PATCH" and tools.count("update_entry") == 0


async def test_reject_rule_replies_without_review(env):
    app, tools, _ = env([GHI])
    uri = tools.add_file("valid.xml")
    data = tools.files[uri].replace(b"<TgTTTBSo>33.000.000</TgTTTBSo>", b"<TgTTTBSo></TgTTTBSo>")
    assert data != tools.files[uri]
    tools.files[uri] = data
    out, _ = await _start(app, uri)
    assert _pending(out) is None and out["outcome"] == "rejected_rule" and "TOTAL_UNREADABLE" in out["reply"]


async def test_no_side_effect_before_interrupt(env):
    app, tools, _ = env([GHI])
    out, cfg = await _start(app, tools.add_file("valid.xml"))
    calls_before = list(tools.calls)
    out = await app.ainvoke(Command(resume={"action": "approve"}), cfg)
    after = tools.calls[len(calls_before):]
    assert [n for n, _ in after] == ["add_entry"]  # resume re-runs human_review without calling tools


async def test_bad_resume_action_writes_nothing(env):
    app, tools, _ = env([GHI])
    out, cfg = await _start(app, tools.add_file("valid.xml"))
    out = await app.ainvoke(Command(resume={"action": "delete_everything"}), cfg)
    assert out["outcome"] == "error:BAD_ACTION" and _entries(tools) == []



# ---------------------------------------------------------------- Phase 3: questions

Q_TODAY = date(2026, 12, 14)


def _q_app(tmp_path, commands, saver=None):
    s = _settings()
    tools = FakeTools(tmp_path / "ledger.db", s)
    brain = FakeBrain(commands)
    app = build_graph(tools, brain, s, saver or InMemorySaver(), today=lambda: Q_TODAY)
    return app, tools, brain


async def _ask(app, text, tid="q1"):
    cfg = {"configurable": {"thread_id": tid}}
    return await app.ainvoke({"thread_id": tid, "text": text}, cfg), cfg


async def test_question_periods_are_normalized_by_code(tmp_path):
    cmd = ParsedCommand(intent="truy_van_tong_hop", slots={"period_texts": ["tháng trước"]}, confidence=0.95)
    app, _, _ = _q_app(tmp_path, [cmd])
    out, _ = await _ask(app, "tháng trước chi bao nhiêu?")
    assert out["periods"] == [DateRange(text="tháng trước", date_from="2026-11-01", date_to="2026-11-30")]


async def test_unknown_period_asks_without_llm_answer(tmp_path):
    cmd = ParsedCommand(intent="truy_van_tong_hop", slots={"period_texts": ["dạo này"]}, confidence=0.95)
    app, _, _ = _q_app(tmp_path, [cmd])
    out, _ = await _ask(app, "dạo này chi bao nhiêu?")
    assert out["reply"].startswith("Tôi chưa hiểu khoảng thời gian 'dạo này'")
    assert out["outcome"] == "need_period"


async def test_clarify_answer_keeps_original_text(tmp_path):
    vague = ParsedCommand(intent="hoi_quy_dinh", confidence=0.3)
    clear = ParsedCommand(intent="truy_van_tong_hop", confidence=0.95)
    app, _, brain = _q_app(tmp_path, [vague, clear])
    out, cfg = await _ask(app, "chi bao nhiêu?")
    assert _pending(out)["question"] == "Bạn muốn hỏi số liệu trong sổ hay hỏi quy định?"
    await app.ainvoke(Command(resume={"text": "số liệu"}), cfg)
    assert brain.texts[1] == "chi bao nhiêu?\n(Người dùng nói thêm: số liệu)"


async def test_checkpoint_with_periods_resumes(tmp_path):
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    vague = ParsedCommand(intent="truy_van_tong_hop", slots={"period_texts": ["quý 3"]}, confidence=0.3)
    async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "cp.db")) as saver:
        app, _, _ = _q_app(tmp_path, [vague], saver=saver)
        out, cfg = await _ask(app, "quý 3 chi bao nhiêu?")
        assert _pending(out)["type"] == "clarify"
    async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "cp.db")) as saver:
        app, _, _ = _q_app(tmp_path, [], saver=saver)
        snap = await app.aget_state(cfg)
        assert snap.values["periods"][0] == DateRange(text="quý 3", date_from="2026-07-01", date_to="2026-09-30")


async def test_today_vn_works_without_tz_database():
    """Windows has no IANA tz database (no tzdata package): today must still resolve, in UTC+7."""
    from datetime import datetime, timedelta, timezone

    from agent.nodes import _today_vn

    now_utc = datetime.now(timezone.utc)
    assert _today_vn() in {(now_utc + timedelta(hours=7)).date(), (now_utc + timedelta(hours=7, seconds=5)).date()}


async def test_nested_period_texts_are_flattened(tmp_path):
    """Real LLM (smoke q16) sent period_texts as [["tháng này"], ["tháng trước"]]."""
    cmd = ParsedCommand(intent="truy_van_tong_hop", slots={"period_texts": [["tháng này"], ["tháng trước"]]},
                        confidence=0.95)
    app, _, _ = _q_app(tmp_path, [cmd])
    out, _ = await _ask(app, "tháng này so với tháng trước")
    assert out["unknown_period"] is None
    assert [p.text for p in out["periods"]] == ["tháng này", "tháng trước"]



# ---------------------------------------------------------------- Phase 2b: invoices read from photos


async def test_image_invoice_always_reviewed(env):
    app, tools, _ = env([GHI])
    out, _ = await _start(app, tools.add_file("valid.xml", ".jpg"))
    pending = _pending(out)
    assert pending is not None and "source:image" in out["reasons"]
    assert tools.count("add_entry") == 0


async def test_same_invoice_from_xml_has_no_image_reason(env):
    app, tools, _ = env([GHI])
    out, _ = await _start(app, tools.add_file("valid.xml"))
    assert "source:image" not in (out.get("reasons") or [])


async def test_image_reject_rule_still_rejects(env):
    app, tools, _ = env([GHI])
    uri = tools.add_file("valid.xml", ".jpg")
    tools.files[uri] = tools.files[uri].replace(b"<TgTTTBSo>33.000.000</TgTTTBSo>", b"<TgTTTBSo></TgTTTBSo>")
    out, _ = await _start(app, uri)
    assert out["outcome"] == "rejected_rule"


async def test_vlm_unavailable_message(env):
    app, tools, _ = env([GHI])
    tools.vlm_error = "VLM_UNAVAILABLE"
    out, _ = await _start(app, tools.add_file("valid.xml", ".jpg"))
    assert out["outcome"] == "error:VLM_UNAVAILABLE" and "model đọc ảnh" in out["reply"]
