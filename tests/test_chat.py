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

    async def answer(self, question, periods, config=None):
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
