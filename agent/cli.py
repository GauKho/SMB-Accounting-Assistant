"""Command line for the ledger flow (spec 5.5, Phase 2a).

New turn:   python -m agent.cli --file hoa_don.xml --text "ghi hóa đơn này"
Resume:     python -m agent.cli --thread <id> --approve | --reject | --edit total_amount=33.000.000
Clarify:    python -m agent.cli --thread <id> --text "ghi hóa đơn này"
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

os.environ.setdefault("LOG_STDERR_LEVEL", "WARNING")  # the console shows replies; logs go to LOG_DIR
import uuid
from contextlib import AsyncExitStack
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from agent.graph import build_graph
from agent.mcp_client import call_tool, open_tools
from agent.nodes import EDITABLE_FIELDS, MONEY_FIELDS, _vnd, parse_money_edit
from agent.state import Brain
from config import Settings
from core.file_store import LocalFileStore
from observability import setup_tracing

ALLOWED_SUFFIXES = {".xml", ".pdf"}


class UsageError(Exception):
    pass


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent.cli", description="Ghi sổ từ hóa đơn điện tử (XML/PDF).")
    p.add_argument("--file", type=Path)
    p.add_argument("--text")
    p.add_argument("--thread")
    act = p.add_mutually_exclusive_group()
    act.add_argument("--approve", action="store_true")
    act.add_argument("--reject", action="store_true")
    p.add_argument("--edit", action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--user", default="cli")
    return p


def _parse_edits(items: list[str]) -> dict:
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


def _resume_value(args, pending: dict) -> dict:
    """Map flags to the resume payload; refuse anything the pending step does not accept."""
    wants_action = args.approve or args.reject or bool(args.edit)
    if pending["type"] == "clarify":
        if wants_action or not args.text:
            raise UsageError("Lượt này đang chờ câu trả lời: dùng --text \"...\".")
        return {"text": args.text}
    if args.text or not wants_action:
        raise UsageError("Lượt này đang chờ duyệt: dùng --approve, --reject hoặc --edit KEY=VALUE.")
    if args.edit and (args.approve or args.reject):
        raise UsageError("--edit không dùng cùng --approve/--reject.")
    action = "approve" if args.approve else "reject" if args.reject else "edit"
    if action not in pending["allowed"]:
        raise UsageError(f"Bước này chỉ cho: {', '.join(pending['allowed'])}.")
    return {"action": action, "fields": _parse_edits(args.edit)} if action == "edit" else {"action": action}


def _render_pending(thread_id: str, p: dict) -> str:
    head = f"thread: {thread_id}"
    if p["type"] == "clarify":
        return f"{head}\n{p['question']}\nTrả lời: python -m agent.cli --thread {thread_id} --text \"...\""
    lines = [head, "Cần duyệt trước khi ghi sổ:"]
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
    flags = {"approve": "--approve", "reject": "--reject", "edit": "--edit KEY=VALUE"}
    lines.append(f"Chạy: python -m agent.cli --thread {thread_id} " + " | ".join(flags[a] for a in p["allowed"]))
    return "\n".join(lines)


def _pending(snapshot) -> dict | None:
    return snapshot.interrupts[0].value if snapshot.interrupts else None


async def run(argv: list[str], *, brain: Brain | None = None, settings: Settings | None = None) -> tuple[int, str]:
    args = build_parser().parse_args(argv)
    s = settings or Settings()
    try:
        if not args.thread:
            if not args.text:
                raise UsageError("Lượt mới cần --text (và --file khi ghi hóa đơn).")
            if args.approve or args.reject or args.edit:
                raise UsageError("--approve/--reject/--edit chỉ dùng với --thread.")
            if args.file and args.file.suffix.lower() not in ALLOWED_SUFFIXES:
                raise UsageError("Chỉ nhận file .xml hoặc .pdf.")
            if args.file and not args.file.is_file():
                raise UsageError(f"Không thấy file {args.file}.")
            if args.file and args.file.stat().st_size > s.max_file_mb * 1024 * 1024:
                raise UsageError(f"File lớn hơn {s.max_file_mb} MB.")
    except UsageError as e:
        return 2, str(e)

    s.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncExitStack() as stack:
        saver = await stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(s.checkpoint_path)))
        tools = await open_tools(stack, ["invoice", "ledger"], s)
        if brain is None:
            from agent.brain import OpenAIBrain  # LLM client only when actually used

            brain = OpenAIBrain(s, await call_tool(tools["list_categories"], {}))
        app = build_graph(tools, brain, s, saver)
        tracer = setup_tracing(s)

        async def invoke(payload, thread_id: str, trace_name: str):
            """One graph run = one Langfuse trace; resumes share the thread's session."""
            cfg = {"configurable": {"thread_id": thread_id}}
            if tracer is None:
                return await app.ainvoke(payload, cfg), None
            from langfuse import propagate_attributes
            from langfuse.langchain import CallbackHandler

            handler = CallbackHandler()
            with propagate_attributes(trace_name=trace_name, session_id=thread_id, user_id=args.user,
                                      tags=["agent.cli"]):
                out = await app.ainvoke(payload, {**cfg, "callbacks": [handler], "run_name": trace_name})
            trace_id = handler.last_trace_id
            tracer.flush()  # short-lived CLI process: send before exit
            return out, tracer.get_trace_url(trace_id=trace_id) if trace_id else None

        if args.thread:
            cfg = {"configurable": {"thread_id": args.thread}}
            snapshot = await app.aget_state(cfg)
            if not snapshot.values:
                return 2, f"Không có lượt {args.thread}."
            pending = _pending(snapshot)
            if pending is None:
                return 2, f"Lượt {args.thread} không còn chờ gì; không thực hiện."
            try:
                value = _resume_value(args, pending)
            except UsageError as e:
                return 2, str(e)
            out, trace_url = await invoke(Command(resume=value), args.thread, "ledger-resume")
            thread_id = args.thread
        else:
            file_uri = None
            if args.file:
                store = LocalFileStore(s.files_dir)
                file_uri = store.save(args.file.read_bytes(), args.file.suffix.lower())
            thread_id = str(uuid.uuid4())
            out, trace_url = await invoke(
                {"thread_id": thread_id, "user_id": args.user, "text": args.text, "file_uri": file_uri},
                thread_id, "ledger-turn")

        trace = f"\ntrace: {trace_url}" if trace_url else ""
        if out.get("__interrupt__"):
            return 0, _render_pending(thread_id, out["__interrupt__"][0].value) + trace
        code = 1 if (out.get("outcome") or "").startswith("error:") else 0
        return code, f"thread: {thread_id}\n{out['reply']}{trace}"


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    code, text = asyncio.run(run(sys.argv[1:]))
    print(text, file=sys.stdout if code == 0 else sys.stderr)
    sys.exit(code)


if __name__ == "__main__":
    main()
