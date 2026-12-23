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
from pathlib import Path

from agent.brain import ModelReplyError
from agent.session import (MODEL_REPLY_MESSAGE, AgentSession, UsageError, check_upload, describe_pending,
                           parse_edits)
from agent.state import Brain
from config import Settings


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
    return {"action": action, "fields": parse_edits(args.edit)} if action == "edit" else {"action": action}


def _render_pending(thread_id: str, p: dict) -> str:
    lines = [f"thread: {thread_id}", *describe_pending(p)]
    if p["type"] == "clarify":
        lines.append(f"Trả lời: python -m agent.cli --thread {thread_id} --text \"...\"")
    else:
        flags = {"approve": "--approve", "reject": "--reject", "edit": "--edit KEY=VALUE"}
        lines.append(f"Chạy: python -m agent.cli --thread {thread_id} " + " | ".join(flags[a] for a in p["allowed"]))
    return "\n".join(lines)


async def run(argv: list[str], *, brain: Brain | None = None, settings: Settings | None = None) -> tuple[int, str]:
    args = build_parser().parse_args(argv)
    s = settings or Settings()
    try:
        if not args.thread:
            if not args.text:
                raise UsageError("Lượt mới cần --text (và --file khi ghi hóa đơn).")
            if args.approve or args.reject or args.edit:
                raise UsageError("--approve/--reject/--edit chỉ dùng với --thread.")
            if args.file:
                check_upload(args.file, s)
    except UsageError as e:
        return 2, str(e)

    async with AgentSession(s, servers=["invoice", "ledger"], brain=brain, tag="agent.cli") as session:
        try:
            if args.thread:
                pending = await session.pending(args.thread)
                if pending is None:
                    return 2, f"Lượt {args.thread} không còn chờ gì; không thực hiện."
                r = await session.resume(args.thread, _resume_value(args, pending), user=args.user)
            else:
                r = await session.start(args.text, args.file, user=args.user)
        except UsageError as e:
            return 2, str(e)
        except ModelReplyError:
            return 1, MODEL_REPLY_MESSAGE
    trace = f"\ntrace: {r.trace_url}" if r.trace_url else ""
    if r.pending is not None:
        return 0, _render_pending(r.thread_id, r.pending) + trace
    code = 1 if (r.outcome or "").startswith("error:") else 0
    return code, f"thread: {r.thread_id}\n{r.reply}{trace}"


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    code, text = asyncio.run(run(sys.argv[1:]))
    print(text, file=sys.stdout if code == 0 else sys.stderr)
    sys.exit(code)


if __name__ == "__main__":
    main()
