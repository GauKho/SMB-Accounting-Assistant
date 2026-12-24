"""One agent session (real MCP servers, checkpointer, graph, tracing) shared by agent.cli and agent.chat."""

from __future__ import annotations

import asyncio
import time
import uuid
from contextlib import AsyncExitStack
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.store.sqlite.aio import AsyncSqliteStore
from langgraph.types import Command
from pydantic import BaseModel

from agent.graph import build_graph
from agent.mcp_client import call_tool, open_tools, qa_tools
from agent.nodes import EDITABLE_FIELDS, MONEY_FIELDS, _vnd, parse_money_edit
from agent.state import Brain
from config import Settings
from core.file_store import ALLOWED_SUFFIXES, make_file_store
from core.schemas import FIELD_LABELS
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


MEMORY_TURNS = 3  # finished turns of a chat shown to the rewrite step
MEMORY_CHARS = 600  # per question or reply kept in memory


MODEL_REPLY_MESSAGE = ("LLM trả lời không đúng dạng (đã thử lại một lần), nên chưa xử lý được lượt này. "
                       "Gửi lại câu sau ít phút; nếu lặp lại, kiểm tra hạn mức hoặc model trong .env.")
QUOTA_MESSAGE = ("LLM đã hết lượt gọi (429). Chờ hạn mức làm mới, hoặc đổi OPENAI_BASE_URL/OPENAI_MODEL/"
                 "OPENAI_API_KEY trong .env.")


def is_quota_error(exc: BaseException) -> bool:
    """The LLM endpoint refused for rate or free-usage limits (HTTP 429)."""
    return getattr(exc, "status_code", None) == 429


class UsageError(Exception):
    pass


class TurnResult(BaseModel):
    thread_id: str
    conversation_id: str | None = None
    understood: str | None = None  # the follow-up as the agent rewrote it, when it differs from what was typed
    reply: str | None
    pending: dict | None
    outcome: str | None
    tools_used: list[str] = []
    ms: int
    trace_url: str | None = None


def _check_conversation(conversation_id: str | None) -> str | None:
    """Ids are made here (uuid4) and only echoed back by clients: anything else is refused."""
    if conversation_id is None:
        return None
    try:
        return str(uuid.UUID(conversation_id))
    except ValueError:
        raise UsageError("conversation_id không hợp lệ.") from None


def _check_suffix(suffix: str) -> None:
    if suffix.lower() not in ALLOWED_SUFFIXES:
        raise UsageError("Chỉ nhận file .xml, .pdf, .jpg, .jpeg hoặc .png.")


def _check_size(size: int, settings: Settings) -> None:
    if size > settings.max_file_mb * 1024 * 1024:
        raise UsageError(f"File lớn hơn {settings.max_file_mb} MB.")


def check_upload(path: Path, settings: Settings) -> None:
    _check_suffix(path.suffix)
    if not path.is_file():
        raise UsageError(f"Không thấy file {path}.")
    _check_size(path.stat().st_size, settings)


def check_upload_bytes(data: bytes, suffix: str, settings: Settings) -> None:
    _check_suffix(suffix)
    _check_size(len(data), settings)


def server_dead(exc: BaseException) -> bool:
    """A closed stdio connection to an MCP server (the child process died)."""
    for e in getattr(exc, "exceptions", None) or [exc]:
        if type(e).__name__ in ("ClosedResourceError", "BrokenResourceError") or "Connection closed" in str(e):
            return True
        if e.__cause__ is not None and server_dead(e.__cause__):
            return True
    return False


def parse_edits(items: list[str]) -> dict:
    fields = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise UsageError(f"--edit cần dạng KEY=VALUE: {item!r}")
        fields[key.strip()] = value.strip()
    return validate_fields(fields)


def validate_fields(fields: dict) -> dict:
    """Editable fields only; money values must parse. Values come back as stripped strings."""
    fields = {k: str(v).strip() for k, v in fields.items()}
    bad = sorted(set(fields) - EDITABLE_FIELDS)
    if bad:
        raise UsageError(f"Không sửa được trường {', '.join(bad)}. Sửa được: {', '.join(sorted(EDITABLE_FIELDS))}")
    for key in sorted(set(fields) & MONEY_FIELDS):
        try:
            parse_money_edit(fields[key])
        except ValueError:
            raise UsageError(f"--edit {key}: không đọc được số tiền {fields[key]!r} (viết như 33.000.000).") from None
    return fields


def check_answer(pending: dict, answer: dict) -> dict:
    """The resume value for a paused step, or UsageError when the answer does not fit it."""
    if pending["type"] == "clarify":
        text = answer.get("text")
        if not isinstance(text, str) or not text.strip():
            raise UsageError("Lượt này đang chờ câu trả lời bằng chữ.")
        return {"text": text.strip()}
    action = answer.get("action")
    if action not in pending["allowed"]:
        raise UsageError(f"Bước này chỉ cho: {', '.join(pending['allowed'])}.")
    if action != "edit":
        return {"action": action}
    fields = validate_fields(answer.get("fields") or {})
    if not fields:
        raise UsageError("Chưa sửa trường nào.")
    return {"action": "edit", "fields": fields}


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
        lines.append("  sửa thành: " + ", ".join(f"{FIELD_LABELS.get(k, k)} = {v}" for k, v in proposal["patch"].items()))
    else:
        for key, value in proposal.items():
            lines.append(f"  {FIELD_LABELS.get(key, key)}: {_vnd(value) if isinstance(value, int) else value}")
        if p.get("category"):
            lines.append(f"  danh mục: {p['category']['name']} (độ tin cậy {p['category']['confidence']:.2f})")
    lines.append(f"  {p.get('reasons_text') or 'lý do cần duyệt: ' + (', '.join(p['reasons']) or '-')}")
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
            # chat memory: last finished turns per conversation, in the same file as the checkpoints
            self.store = await self._stack.enter_async_context(AsyncSqliteStore.from_conn_string(str(s.checkpoint_path)))
            await self.store.setup()
            tools = self.tools = await open_tools(self._stack, self.servers, s)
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

    async def start(self, text: str, file: Path | None = None, user: str = "cli", *,
                    upload: tuple[bytes, str] | None = None, conversation_id: str | None = None) -> TurnResult:
        """upload=(data, suffix): a file that arrived as bytes (web API) instead of a path.
        conversation_id: the chat this turn continues (from an earlier TurnResult); None starts a new chat."""
        conversation_id = _check_conversation(conversation_id) or str(uuid.uuid4())
        if file is not None and upload is not None:
            raise UsageError("Chỉ gửi một file mỗi lượt.")
        if file is not None:
            check_upload(file, self.s)
            upload = (file.read_bytes(), file.suffix)
        elif upload is not None:
            check_upload_bytes(*upload, self.s)
        file_uri = make_file_store(self.s).save(upload[0], upload[1].lower()) if upload else None
        thread_id = str(uuid.uuid4())
        # shortcut: name picked before the run (a file means a ledger turn), so an edit without a file is a qa-turn
        name = "ledger-turn" if upload is not None else "qa-turn"
        payload = {"thread_id": thread_id, "user_id": user, "text": text, "file_uri": file_uri,
                   "conversation_id": conversation_id, "history": await self.recent_turns(conversation_id)}
        return await self._run(payload, thread_id, name, user, conversation_id)

    async def resume(self, thread_id: str, value: dict, user: str = "cli") -> TurnResult:
        snap = await self.app.aget_state({"configurable": {"thread_id": thread_id}})
        conversation_id = snap.values.get("conversation_id") if snap.values else None
        return await self._run(Command(resume=value), thread_id, "ledger-resume", user, conversation_id)

    async def recent_turns(self, conversation_id: str) -> list[dict]:
        item = await self.store.aget(("chat", conversation_id), "recent")
        return item.value["turns"] if item else []

    async def _remember(self, conversation_id: str, question: str, reply: str) -> None:
        turns = await self.recent_turns(conversation_id) + [{"q": question[:MEMORY_CHARS], "a": reply[:MEMORY_CHARS]}]
        await self.store.aput(("chat", conversation_id), "recent", {"turns": turns[-MEMORY_TURNS:]})

    async def read_tool(self, name: str, args: dict):
        """Read-only ledger tools for the web page (ledger tab, category picker)."""
        if name not in ("list_entries", "list_categories"):
            raise UsageError(f"Không gọi được tool {name}.")
        return await call_tool(self.tools[name], args)

    async def pending(self, thread_id: str) -> dict | None:
        """The paused step of a turn, or None; UsageError when the turn does not exist."""
        snap = await self.app.aget_state({"configurable": {"thread_id": thread_id}})
        if not snap.values:
            raise UsageError(f"Không có lượt {thread_id}.")
        return snap.interrupts[0].value if snap.interrupts else None

    async def _run(self, payload, thread_id: str, trace_name: str, user: str,
                   conversation_id: str | None) -> TurnResult:
        """One graph run = one Langfuse trace; the turns of one chat share a Langfuse session."""
        cfg = {"configurable": {"thread_id": thread_id}}
        t0, trace_url = time.perf_counter(), None
        if self.tracer is None:
            out = await self.app.ainvoke(payload, cfg)
        else:
            from langfuse import propagate_attributes
            from langfuse.langchain import CallbackHandler

            handler = CallbackHandler()
            with propagate_attributes(trace_name=trace_name, session_id=conversation_id or thread_id, user_id=user,
                                      tags=[self.tag]):
                out = await self.app.ainvoke(payload, {**cfg, "callbacks": [handler], "run_name": trace_name})
            self.tracer.flush()  # short-lived processes: send before exit
            if handler.last_trace_id:
                trace_url = self.tracer.get_trace_url(trace_id=handler.last_trace_id)
        intr = out.get("__interrupt__")
        asked, text = out.get("asked"), out.get("text")
        if conversation_id and not intr and out.get("reply"):  # a turn waiting for review is not remembered yet
            await self._remember(conversation_id, text or "", out["reply"])
        return TurnResult(thread_id=thread_id, conversation_id=conversation_id,
                          understood=text if asked and text != asked else None,
                          reply=None if intr else out.get("reply"),
                          pending=intr[0].value if intr else None, outcome=out.get("outcome"),
                          tools_used=out.get("tools_used") or [], ms=int((time.perf_counter() - t0) * 1000),
                          trace_url=trace_url)
