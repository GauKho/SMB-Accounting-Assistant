"""Langfuse tracing: masking at export and off-without-keys (no network)."""
import json

from config import Settings
from observability import mask_span_attributes, setup_tracing


def test_tracing_off_without_keys():
    assert setup_tracing(Settings(_env_file=None)) is None


def test_mask_span_attributes_masks_tax_ids_in_plain_and_json_values():
    attrs = {
        "langfuse.observation.input": json.dumps({"messages": [{"content": "MST 0312 345 678, SĐT +84901234567"}]}),
        "langfuse.observation.output": json.dumps({"seller_tax_id": "0312345678", "total_amount": 1250000}),
        "langfuse.trace.name": "ledger-turn",
        "gen_ai.prompt.0.content": "ghi hoa don cua MST 0312345678-001",
        "langfuse.observation.usage_details": 12,
    }
    out = mask_span_attributes(attrs)
    blob = json.dumps(out, ensure_ascii=False)
    for digits in ("0312345678", "0312 345 678", "901234567"):
        assert digits not in blob
    assert "1250000" in blob  # money is not a tax id
    assert "langfuse.trace.name" not in out and "langfuse.observation.usage_details" not in out  # unchanged keys not patched


def test_qa_generation_is_named():
    from agent.qa import default_model

    model = default_model(Settings(_env_file=None, openai_api_key="sk-test", openai_base_url="http://localhost:1/v1"))
    assert model.name == "answer-question"


# ---------------------------------------------------------------- trace names per turn (fake tracer, real MCP)

import os  # noqa: E402
import shutil  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from langchain_core.callbacks import BaseCallbackHandler  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "einvoice"


class _FakeTracer:
    def flush(self):
        pass

    def get_trace_url(self, trace_id):
        return f"https://trace/{trace_id}"


@pytest.mark.asyncio
async def test_session_trace_names(tmp_path, monkeypatch):
    import contextlib

    import langfuse
    import langfuse.langchain

    from agent.qa import QAResult
    from agent.session import AgentSession
    from agent.state import ParsedCommand
    from tests.fake_brain import FakeBrain

    seen = []

    @contextlib.contextmanager
    def fake_propagate(**kw):
        seen.append(kw)
        yield

    class FakeHandler(BaseCallbackHandler):
        last_trace_id = "t1"

    class FakeQA:
        async def answer(self, question, periods, config=None, rules_first=False):
            return QAResult(reply="ok")

    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr("agent.session.setup_tracing", lambda s: _FakeTracer())
    monkeypatch.setattr(langfuse, "propagate_attributes", fake_propagate)
    monkeypatch.setattr(langfuse.langchain, "CallbackHandler", FakeHandler)
    s = Settings(_env_file=None, database_path=tmp_path / "l.db", checkpoint_path=tmp_path / "cp.db",
                 files_dir=tmp_path / "files")
    brain = FakeBrain([ParsedCommand(intent="truy_van_tong_hop", confidence=0.95),
                       ParsedCommand(intent="ghi_chung_tu", confidence=0.95)])
    async with AgentSession(s, servers=["invoice", "ledger"], brain=brain, qa=FakeQA()) as session:
        q = await session.start("tháng này chi bao nhiêu?")
        w = await session.start("ghi hóa đơn này", FIX / "total_mismatch.xml")
        r = await session.resume(w.thread_id, {"action": "reject"})
    assert [x["trace_name"] for x in seen] == ["qa-turn", "ledger-turn", "ledger-resume"]
    # one Langfuse session per chat: the resume stays in the session of the turn it continues
    assert [x["session_id"] for x in seen] == [q.conversation_id, w.conversation_id, w.conversation_id]
    assert q.conversation_id != w.conversation_id
    assert q.trace_url == "https://trace/t1" and r.outcome


@pytest.mark.asyncio
@pytest.mark.skipif(os.environ.get("RUN_LANGFUSE_IT") != "1", reason="needs Langfuse Cloud keys and network")
async def test_trace_has_no_pii(tmp_path, monkeypatch):
    """Integration: a fake invoice with MST/phone digits, traced to Langfuse Cloud, read back via API v2."""
    import httpx

    from agent.session import AgentSession
    from agent.state import ParsedCommand
    from tests.fake_brain import FakeBrain

    src = (FIX / "valid.xml").read_text(encoding="utf-8")
    xml = src.replace("0101234567", "9912345678").replace("Cong ty TNHH Dich Vu XYZ", "Cong ty XYZ SDT 0901234567")
    path = tmp_path / "pii.xml"
    path.write_text(xml, encoding="utf-8")
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    s = Settings()  # .env with Langfuse keys
    s.database_path, s.checkpoint_path, s.files_dir = tmp_path / "l.db", tmp_path / "cp.db", tmp_path / "files"
    async with AgentSession(s, servers=["invoice", "ledger"], brain=FakeBrain([ParsedCommand(
            intent="ghi_chung_tu", confidence=0.95)])) as session:
        r = await session.start("ghi hóa đơn này", path)
    trace_id = r.trace_url.rsplit("/", 1)[-1]
    auth = (s.langfuse_public_key, s.langfuse_secret_key)
    body = ""
    for _ in range(20):  # ingestion is async
        resp = httpx.get(f"{s.langfuse_base_url}/api/public/v2/observations",
                         params={"traceId": trace_id, "fields": "core,basic,io"}, auth=auth, timeout=30)
        body = resp.text
        if resp.status_code == 200 and resp.json().get("data"):
            break
        import asyncio
        await asyncio.sleep(3)
    assert "9912345678" not in body and "0901234567" not in body and body
