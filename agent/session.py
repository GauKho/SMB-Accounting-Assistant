"""One agent session (real MCP servers, checkpointer, graph, tracing) shared by agent.cli and agent.chat."""

from __future__ import annotations

import asyncio
import time
import uuid
from contextlib import AsyncExitStack
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command
from pydantic import BaseModel

from agent.graph import build_graph
from agent.mcp_client import call_tool, open_tools, qa_tools
from agent.nodes import EDITABLE_FIELDS, MONEY_FIELDS, _vnd, parse_money_edit
from agent.state import Brain
from config import Settings
from core.file_store import ALLOWED_SUFFIXES, make_file_store
from observability import setup_tracing



def ignore_close_errors() -> None:
    """Hide the Windows ProactorEventLoop noise printed when a peer already closed an HTTP socket
    ("Exception in callback _ProactorBasePipeTransport._call_connection_lost"): OSError raised by
    shutdown() during cleanup. Every other loop error is still reported."""
    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()

    def handler(loop, context):
        if isinstance(context.get("exception"), OSError) and "_call_connection_lost" in context.get("message", ""):
            return
        if previous is not None:
            previous(loop, context)
        else:
            loop.default_exception_handler(context)

    loop.set_exception_handler(handler)


QUOTA_MESSAGE = ("LLM đã hết lượt gọi (429). Chờ hạn mức làm mới, hoặc đổi OPENAI_BASE_URL/OPENAI_MODEL/"
                 "OPENAI_API_KEY trong .env.")


def is_quota_error(exc: BaseException) -> bool:
    """The LLM endpoint refused for rate or free-usage limits (HTTP 429)."""
    return getattr(exc, "status_code", None) == 429


class UsageError(Exception):
    pass


class TurnResult(BaseModel):
    thread_id: str
    reply: str | None
    pending: dict | None
    outcome: str | None
    tools_used: list[str] = []
    ms: int
    trace_url: str | None = None


def check_upload(path: Path, settings: Settings) -> None:
    if path.suffix.lower() not in ALLOWED_SUFFIXES:
        raise UsageError("Chỉ nhận file .xml, .pdf, .jpg, .jpeg hoặc .png.")
    if not path.is_file():
        raise UsageError(f"Không thấy file {path}.")
    if path.stat().st_size > settings.max_file_mb * 1024 * 1024:
        raise UsageError(f"File lớn hơn {settings.max_file_mb} MB.")


def parse_edits(items: list[str]) -> dict:
    fields = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise UsageError(f"--edit cần dạng KEY=VALUE: {item!r}")
        fields[key.strip()] = value.strip()
    bad = sorted(set(fields) - EDITABLE_FIELDS)
    if bad:
        raise UsageError(f"Không sửa được trường {', '.join(bad)}. Sửa được: {', '.join(sorted(EDITABLE_FIELDS))}")
    for key in sorted(set(fields) & MONEY_FIELDS):
        try:
            parse_money_edit(fields[key])
        except ValueError:
            raise UsageError(f"--edit {key}: không đọc được số tiền {fields[key]!r} (viết như 33.000.000).") from None
    return fields


def describe_pending(p: dict) -> list[str]:
    """Lines shown for a paused turn (without the thread line or the how-to-answer line)."""
    if p["type"] == "clarify":
        return [p["question"]]
    lines = ["Cần duyệt trước khi ghi sổ:"]
    proposal = p["proposal"]
    if "patch" in proposal:
        before = proposal["before"]
        lines.append(f"  bút toán #{before['id']}: {before.get('vendor') or '?'}, "
                     f"{before.get('invoice_symbol')}/{before.get('invoice_number')}, "
                     f"tổng {_vnd(before.get('total_amount'))}, danh mục {before.get('category')}")
        lines.append(f"  sửa thành: {proposal['patch']}")
    else:
        for key, value in proposal.items():
            lines.append(f"  {key}: {_vnd(value) if isinstance(value, int) else value}")
        if p.get("category"):
            lines.append(f"  danh mục: {p['category']['name']} (độ tin cậy {p['category']['confidence']:.2f})")
    lines.append(f"  lý do cần duyệt: {', '.join(p['reasons']) or '-'}")
    return lines


class AgentSession:
    def __init__(self, settings: Settings, *, servers: list[str], brain: Brain | None = None, qa=None,
                 tag: str = "agent.chat"):
        self.s, self.servers, self.brain, self.qa, self.tag = settings, servers, brain, qa, tag
        self._stack = AsyncExitStack()

    async def __aenter__(self) -> "AgentSession":
        s = self.s
        s.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            saver = await self._stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(s.checkpoint_path)))
            tools = await open_tools(self._stack, self.servers, s)
            if self.brain is None:
                from agent.brain import OpenAIBrain  # LLM client only when actually used

                self.brain = OpenAIBrain(s, await call_tool(tools["list_categories"], {}))
            if self.qa is None and s.llm_api_key and "ledger" in self.servers:
                from agent.qa import AgentQA, default_model

                self.qa = AgentQA(default_model(s), qa_tools(tools))
        except BaseException:
            await self._stack.aclose()
            raise
        self.app = build_graph(tools, self.brain, s, saver, qa=self.qa)
        self.tracer = setup_tracing(s)
        return self

    async def __aexit__(self, *exc) -> None:
        await self._stack.aclose()

    async def start(self, text: str, file: Path | None = None, user: str = "cli") -> TurnResult:
        file_uri = None
        if file is not None:
            check_upload(file, self.s)
            file_uri = make_file_store(self.s).save(file.read_bytes(), file.suffix.lower())
        thread_id = str(uuid.uuid4())
        # shortcut: name picked before the run (a file means a ledger turn), so an edit without a file is a qa-turn
        name = "ledger-turn" if file is not None else "qa-turn"
        payload = {"thread_id": thread_id, "user_id": user, "text": text, "file_uri": file_uri}
        return await self._run(payload, thread_id, name, user)

    async def resume(self, thread_id: str, value: dict, user: str = "cli") -> TurnResult:
        return await self._run(Command(resume=value), thread_id, "ledger-resume", user)

    async def pending(self, thread_id: str) -> dict | None:
        """The paused step of a turn, or None; UsageError when the turn does not exist."""
        snap = await self.app.aget_state({"configurable": {"thread_id": thread_id}})
        if not snap.values:
            raise UsageError(f"Không có lượt {thread_id}.")
        return snap.interrupts[0].value if snap.interrupts else None

    async def _run(self, payload, thread_id: str, trace_name: str, user: str) -> TurnResult:
        """One graph run = one Langfuse trace; resumes share the thread's session."""
        cfg = {"configurable": {"thread_id": thread_id}}
        t0, trace_url = time.perf_counter(), None
        if self.tracer is None:
            out = await self.app.ainvoke(payload, cfg)
        else:
            from langfuse import propagate_attributes
            from langfuse.langchain import CallbackHandler

            handler = CallbackHandler()
            with propagate_attributes(trace_name=trace_name, session_id=thread_id, user_id=user, tags=[self.tag]):
                out = await self.app.ainvoke(payload, {**cfg, "callbacks": [handler], "run_name": trace_name})
            self.tracer.flush()  # short-lived processes: send before exit
            if handler.last_trace_id:
                trace_url = self.tracer.get_trace_url(trace_id=handler.last_trace_id)
        intr = out.get("__interrupt__")
        return TurnResult(thread_id=thread_id, reply=None if intr else out.get("reply"),
                          pending=intr[0].value if intr else None, outcome=out.get("outcome"),
                          tools_used=out.get("tools_used") or [], ms=int((time.perf_counter() - t0) * 1000),
                          trace_url=trace_url)
