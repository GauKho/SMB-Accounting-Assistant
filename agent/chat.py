"""Terminal chat with the real agent and real MCP servers (spec 5.6).

    .\\.venv\\Scripts\\python -m agent.chat            # sổ thật data/ledger.db
    .\\.venv\\Scripts\\python -m agent.chat --demo     # sổ demo data/ledger_demo.db

Lệnh: /file <đường dẫn> [câu lệnh], /approve, /reject, /edit KEY=VALUE ..., /huy, /thoat.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import Callable

os.environ.setdefault("LOG_STDERR_LEVEL", "WARNING")  # the console shows replies; logs go to LOG_DIR

from agent.brain import ModelReplyError  # noqa: E402
from agent.session import (MODEL_REPLY_MESSAGE, QUOTA_MESSAGE, AgentSession, TurnResult, UsageError,  # noqa: E402
                           describe_pending, ignore_close_errors, is_quota_error, parse_edits, server_dead)
from config import Settings  # noqa: E402

HELP = ("Gõ câu hỏi, hoặc /file <đường dẫn> [câu lệnh] để ghi hóa đơn. "
        "/approve, /reject, /edit KEY=VALUE khi đang chờ duyệt; /huy bỏ lượt chờ; /moi bắt đầu cuộc trò chuyện mới "
        "(quên các câu trước); /thoat để thoát.")
WAIT_REVIEW = "Đang chờ duyệt: /approve, /reject, /edit hoặc /huy."
DEMO_MISSING = "Chưa có sổ demo. Chạy: .\\.venv\\Scripts\\python -m scripts.seed_ledger"


def _split_file(rest: str) -> tuple[Path, str]:
    """'"C:/a b/x.xml" ghi đi' or 'C:/x.xml ghi đi' -> (path, text)."""
    rest = rest.strip()
    if rest.startswith('"') and '"' in rest[1:]:
        end = rest.index('"', 1)
        path, text = rest[1:end], rest[end + 1:]
    else:
        path, _, text = rest.partition(" ")
    if not path:
        raise UsageError("Dùng: /file <đường dẫn> [câu lệnh]")
    return Path(path), text.strip() or "ghi hóa đơn này"


def _render(r: TurnResult) -> list[str]:
    if r.pending is not None:
        lines = describe_pending(r.pending)
        if r.pending["type"] != "clarify":
            flags = {"approve": "/approve", "reject": "/reject", "edit": "/edit KEY=VALUE"}
            lines.append("Gõ: " + " | ".join(flags[a] for a in r.pending["allowed"]) + " | /huy")
        return lines
    meta = [f"hiểu là: {r.understood}"] if r.understood else []
    meta += [", ".join(r.tools_used)] if r.tools_used else []
    meta.append(f"{r.ms / 1000:.1f}".replace(".", ",") + " s")
    if r.trace_url:
        meta.append(r.trace_url)
    return [r.reply or "", "(" + " · ".join(meta) + ")"]


async def chat_loop(session: AgentSession, read_line: Callable[[], str], write: Callable[[str], None]) -> int:
    write(HELP)
    thread, pending = None, None  # the paused turn, if any
    conversation = None  # one chat memory for the whole session (agent/session.py: last 3 turns)
    while True:
        try:
            line = read_line().strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if not line:
            continue
        cmd, _, arg = line.partition(" ")
        try:
            if cmd == "/thoat":
                return 0
            if cmd == "/moi" and not pending:
                conversation = None
                write("Đã bắt đầu cuộc trò chuyện mới.")
                continue
            if cmd == "/huy":
                write("Đã bỏ lượt đang chờ." if pending else "Không có lượt nào đang chờ.")
                thread, pending = None, None
                continue
            if pending and pending["type"] == "clarify" and not line.startswith("/"):
                result = await session.resume(thread, {"text": line})
            elif pending and pending["type"] != "clarify":
                if cmd not in ("/approve", "/reject", "/edit"):
                    write(WAIT_REVIEW)
                    continue
                action = cmd[1:]
                if action not in pending["allowed"]:
                    write(f"Bước này chỉ cho: {', '.join(pending['allowed'])}.")
                    continue
                value = {"action": action}
                if action == "edit":
                    value["fields"] = parse_edits(arg.split())
                result = await session.resume(thread, value)
            elif cmd == "/file":
                path, text = _split_file(arg)
                result = await session.start(text, path, user="chat", conversation_id=conversation)
            elif line.startswith("/"):
                write(HELP)
                continue
            else:
                result = await session.start(line, user="chat", conversation_id=conversation)
        except UsageError as e:
            write(str(e))
            continue
        except KeyboardInterrupt:
            return 0
        except Exception as e:  # one bad turn must not end the chat
            if server_dead(e):
                write("Server đã dừng, mở lại khung chat.")
                return 1
            write(QUOTA_MESSAGE if is_quota_error(e) else MODEL_REPLY_MESSAGE if isinstance(e, ModelReplyError) else
                  f"Lỗi khi xử lý lượt này ({type(e).__name__}). Thử lại hoặc hỏi cách khác.")
            thread, pending = None, None
            continue
        thread, pending = (result.thread_id, result.pending) if result.pending else (None, None)
        conversation = result.conversation_id or conversation
        for out in _render(result):
            write(out)


async def run_chat(argv: list[str], *, read_line: Callable[[], str], write: Callable[[str], None],
                   settings: Settings | None = None, brain=None, qa=None) -> int:
    ignore_close_errors()
    p = argparse.ArgumentParser(prog="agent.chat", description="Khung chat với trợ lý kế toán.")
    p.add_argument("--demo", action="store_true", help="dùng sổ demo data/ledger_demo.db")
    args = p.parse_args(argv)
    s = settings or Settings()
    if args.demo:
        s.database_path, s.checkpoint_path = Path("data/ledger_demo.db"), Path("data/checkpoints_demo.db")
        if not s.database_path.exists():
            write(DEMO_MISSING)
            return 2
    write("Đang nạp model quy định...")
    async with AgentSession(s, servers=["invoice", "ledger", "regulation"], brain=brain, qa=qa) as session:
        return await chat_loop(session, read_line, write)


def main() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    try:
        code = asyncio.run(run_chat(sys.argv[1:], read_line=lambda: input("> "), write=print))
    except KeyboardInterrupt:
        code = 0
    sys.exit(code)


if __name__ == "__main__":
    main()
