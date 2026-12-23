"""agent.chat (Phase 3 Task 5): the chat loop over a real AgentSession (real invoice/ledger MCP), scripted brain, fake QA."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from agent.chat import chat_loop, run_chat
from agent.qa import QAResult
from agent.session import AgentSession
from agent.state import ParsedCommand
from config import Settings
from tests.fake_brain import FakeBrain

FIX = Path(__file__).resolve().parent / "fixtures" / "einvoice"
GHI = ParsedCommand(intent="ghi_chung_tu", confidence=0.95)
HOI = ParsedCommand(intent="truy_van_tong_hop", confidence=0.95)
pytestmark = pytest.mark.asyncio


class FakeQA:
    def __init__(self, *steps):
        self.steps = list(steps) or [QAResult(reply="Tháng này chi 33.000.000 ₫.", tools_used=["query_summary"])]
        self.questions: list[str] = []

    async def answer(self, question, periods, config=None, rules_first=False):
        self.questions.append(question)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


@pytest.fixture
def s(tmp_path, monkeypatch) -> Settings:
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    return Settings(_env_file=None, database_path=tmp_path / "ledger.db", checkpoint_path=tmp_path / "cp.db",
                    files_dir=tmp_path / "files", auto_limit_vnd=100_000_000)


async def _chat(s, lines, brain, qa=None) -> tuple[int, str]:
    feed, out = list(lines), []

    def read_line() -> str:
        if not feed:
            raise EOFError
        return feed.pop(0)

    async with AgentSession(s, servers=["invoice", "ledger"], brain=brain, qa=qa or FakeQA()) as session:
        code = await chat_loop(session, read_line, out.append)
    return code, "\n".join(out)


def _count(s) -> int:
    if not s.database_path.exists():
        return 0
    with sqlite3.connect(s.database_path) as conn:
        return conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]


async def test_chat_question_then_quit(s):
    code, out = await _chat(s, ["tháng này chi bao nhiêu?", "/thoat"], FakeBrain([HOI]))
    assert code == 0 and "Tháng này chi 33.000.000 ₫." in out
    assert "(query_summary · " in out



async def test_chat_remembers_until_moi(s):
    brain = FakeBrain([HOI, HOI, HOI], rewrites=["Tháng 6 chi bao nhiêu?"])
    qa = FakeQA(*[QAResult(reply=f"Đáp {i}.", tools_used=["query_summary"]) for i in range(3)])
    code, out = await _chat(s, ["Tháng 5 chi bao nhiêu?", "còn tháng 6?", "/moi", "còn tháng 7?", "/thoat"], brain, qa)
    assert len(brain.condense_calls) == 1 and qa.questions[1:] == ["Tháng 6 chi bao nhiêu?", "còn tháng 7?"]
    assert "hiểu là: Tháng 6 chi bao nhiêu?" in out and "Đã bắt đầu cuộc trò chuyện mới." in out


async def test_chat_file_then_approve_writes(s, tmp_path):
    folder = tmp_path / "thu muc co dau cach"
    folder.mkdir()
    shutil.copy(FIX / "total_mismatch.xml", folder / "total_mismatch.xml")
    code, out = await _chat(s, [f'/file "{folder / "total_mismatch.xml"}" ghi hóa đơn này', "/approve", "/thoat"],
                            FakeBrain([GHI]))
    assert code == 0 and "Cần duyệt" in out and _count(s) == 1


async def test_chat_pending_review_rejects_plain_text(s):
    code, out = await _chat(s, [f"/file {FIX / 'total_mismatch.xml'} ghi hóa đơn này", "duyệt đi", "/thoat"],
                            FakeBrain([GHI]))
    assert "Đang chờ duyệt: /approve, /reject, /edit hoặc /huy." in out and _count(s) == 0


async def test_chat_huy_drops_pending(s):
    code, out = await _chat(s, [f"/file {FIX / 'total_mismatch.xml'} ghi hóa đơn này", "/huy",
                                "tháng này chi bao nhiêu?", "/thoat"], FakeBrain([GHI, HOI]))
    assert "Tháng này chi 33.000.000 ₫." in out and _count(s) == 0


async def test_chat_clarify_answer(s):
    vague = ParsedCommand(intent="truy_van_tong_hop", confidence=0.3)
    brain, qa = FakeBrain([vague, HOI]), FakeQA()
    code, out = await _chat(s, ["chi bao nhiêu?", "số liệu", "/thoat"], brain, qa)
    assert "Bạn muốn hỏi số liệu trong sổ hay hỏi quy định?" in out
    assert qa.questions == ["chi bao nhiêu?\n(Người dùng nói thêm: số liệu)"]


async def test_chat_blank_line_ignored_and_error_keeps_loop(s):
    qa = FakeQA(RuntimeError("boom"), QAResult(reply="Lần hai ổn.", tools_used=[]))
    code, out = await _chat(s, ["", "   ", "câu một", "câu hai", "/thoat"], FakeBrain([HOI, HOI]), qa)
    assert code == 0 and "Lỗi khi xử lý lượt này" in out and "Lần hai ổn." in out


async def test_chat_eof_exits(s):
    code, _ = await _chat(s, [], FakeBrain([]))
    assert code == 0


async def test_chat_demo_without_db_tells_seed_command(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    out = []
    code = await run_chat(["--demo"], read_line=lambda: "/thoat", write=out.append,
                          settings=Settings(_env_file=None))
    assert code == 2 and out == ["Chưa có sổ demo. Chạy: .\\.venv\\Scripts\\python -m scripts.seed_ledger"]


async def test_close_error_filter_hides_only_proactor_close_noise(caplog):
    import asyncio

    from agent.session import ignore_close_errors

    loop = asyncio.get_running_loop()
    old = loop.get_exception_handler()
    ignore_close_errors()
    try:
        with caplog.at_level("ERROR", logger="asyncio"):
            loop.call_exception_handler({
                "message": "Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)",
                "exception": ConnectionResetError(10054, "An existing connection was forcibly closed")})
            assert caplog.records == []
            loop.call_exception_handler({"message": "Task exception was never retrieved",
                                         "exception": ConnectionResetError(10054, "reset")})
            loop.call_exception_handler({
                "message": "Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)",
                "exception": ValueError("other bug")})
        assert len(caplog.records) == 2
    finally:
        loop.set_exception_handler(old)


async def test_chat_llm_quota_error_says_so(s):
    class RateLimitError(Exception):
        status_code = 429

    code, out = await _chat(s, ["tháng này chi bao nhiêu?", "/thoat"], FakeBrain([HOI]),
                            FakeQA(RateLimitError("Free usage limit reached")))
    assert code == 0 and "LLM đã hết lượt gọi (429)" in out


async def test_check_upload_accepts_images(tmp_path):
    from agent.session import UsageError, check_upload
    from config import Settings
    s = Settings(_env_file=None)
    jpg = tmp_path / "a.JPG"
    jpg.write_bytes(b"\xff\xd8\xff")
    check_upload(jpg, s)
    gif = tmp_path / "a.gif"
    gif.write_bytes(b"GIF89a")
    with pytest.raises(UsageError, match=r"Chỉ nhận file \.xml, \.pdf, \.jpg, \.jpeg hoặc \.png\."):
        check_upload(gif, s)


async def test_chat_unusable_model_reply_says_so_and_keeps_loop(s):
    from agent.brain import ModelReplyError

    code, out = await _chat(s, ["câu một", "câu hai", "/thoat"],
                            FakeBrain([ModelReplyError("parse_intent: no usable reply"), HOI]))
    assert code == 0 and "LLM trả lời không đúng dạng" in out and "AttributeError" not in out
    assert "Tháng này chi 33.000.000 ₫." in out
