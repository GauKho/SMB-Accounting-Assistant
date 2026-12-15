"""Shared checks in agent/session.py used by agent.cli, agent.chat and api.py (Phase 5a Task 2)."""

from __future__ import annotations

import pytest

from agent.session import AgentSession, UsageError, check_answer, check_upload_bytes, validate_fields
from tests.fake_brain import FakeBrain
from tests.test_chat import FIX, GHI, FakeQA, s  # noqa: F401  (fixture s)


def test_check_upload_bytes_rejects_suffix_and_size(s):
    with pytest.raises(UsageError, match="Chỉ nhận file"):
        check_upload_bytes(b"x", ".exe", s)
    with pytest.raises(UsageError, match="MB"):
        check_upload_bytes(b"0" * (s.max_file_mb * 1024 * 1024 + 1), ".xml", s)
    check_upload_bytes(b"<x/>", ".XML", s)


def test_validate_fields():
    assert validate_fields({"total_amount": " 33.000.000 "}) == {"total_amount": "33.000.000"}
    with pytest.raises(UsageError, match="Không sửa được trường"):
        validate_fields({"tax": "1"})
    with pytest.raises(UsageError, match="không đọc được số tiền"):
        validate_fields({"total_amount": "abc"})


REVIEW = {"type": "review", "allowed": ["approve", "edit", "reject"]}


def test_check_answer():
    assert check_answer({"type": "clarify", "question": "?"}, {"text": " số 12 "}) == {"text": "số 12"}
    assert check_answer(REVIEW, {"action": "approve"}) == {"action": "approve"}
    assert check_answer(REVIEW, {"action": "edit", "fields": {"category": "van_chuyen"}}) == \
        {"action": "edit", "fields": {"category": "van_chuyen"}}
    for bad_pending, bad in [({"type": "clarify"}, {"text": "  "}),
                             ({"type": "review", "allowed": ["approve", "reject"]},
                              {"action": "edit", "fields": {"category": "x"}}),
                             (REVIEW, {"action": "edit", "fields": {}}),
                             (REVIEW, {"action": "nope"})]:
        with pytest.raises(UsageError):
            check_answer(bad_pending, bad)


@pytest.mark.asyncio
async def test_start_with_upload_and_read_tool(s):
    xml = (FIX / "total_mismatch.xml").read_bytes()
    async with AgentSession(s, servers=["invoice", "ledger"], brain=FakeBrain([GHI]), qa=FakeQA()) as session:
        r = await session.start("ghi hóa đơn này", upload=(xml, ".xml"))
        assert r.pending and r.pending["type"] == "review"
        await session.resume(r.thread_id, {"action": "approve"})
        rows = await session.read_tool("list_entries", {"limit": 5, "newest_first": True})
        assert rows["total"] == 1
        with pytest.raises(UsageError):
            await session.read_tool("add_entry", {})
