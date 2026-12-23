"""Web backend (Phase 5a, proposal A.7): the only process that runs the agent graph; demo_ui.py calls it over HTTP.

    .\\.venv\\Scripts\\python api.py [--demo]          # http://127.0.0.1:8000
    .\\.venv\\Scripts\\streamlit run demo_ui.py

Local, single user, no auth: binds 127.0.0.1 only.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sqlite3
import sys
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

os.environ.setdefault("LOG_STDERR_LEVEL", "WARNING")

from fastapi.responses import JSONResponse  # noqa: E402
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile  # noqa: E402

from agent.chat import DEMO_MISSING  # noqa: E402
from agent.brain import ModelReplyError  # noqa: E402
from agent.session import (MODEL_REPLY_MESSAGE, QUOTA_MESSAGE, AgentSession, UsageError, check_answer,  # noqa: E402
                           ignore_close_errors, is_quota_error, server_dead)
from config import Settings  # noqa: E402
from core.ledger import Ledger  # noqa: E402
from logs import log_event  # noqa: E402

SERVERS = ["invoice", "ledger", "regulation"]


def read_entries(settings: Settings, limit: int) -> dict:
    """Latest entries straight from the ledger file, read-only: the ledger tab must not wait for a running turn."""
    path = settings.database_path
    if not path.exists():
        return {"entries": [], "total": 0}
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return Ledger(conn, today=date.today, settings=settings).list_entries(limit=limit, newest_first=True)
    finally:
        conn.close()


def create_app(settings: Settings, *, servers: list[str] = SERVERS, brain=None, qa=None,
               demo: bool = False) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        ignore_close_errors()
        async with AgentSession(settings, servers=servers, brain=brain, qa=qa, tag="api") as session:
            app.state.session, app.state.lock = session, asyncio.Lock()
            app.state.turns = (date.today(), 0)
            yield

    app = FastAPI(title="Trợ lý kế toán", lifespan=lifespan)

    @app.middleware("http")
    async def no_browser_posts(request: Request, call_next):
        # Any web page could POST a form to 127.0.0.1 (no CORS preflight for forms). Browsers always send
        # Origin on POST; demo_ui calls from Python and sends none, so a POST with Origin is refused.
        if request.method == "POST" and "origin" in request.headers:
            return JSONResponse({"detail": "Không nhận yêu cầu gửi thẳng từ trình duyệt."}, status_code=403)
        return await call_next(request)

    async def guarded(request: Request, call):
        """One call at a time (one stdio session); map failures to HTTP errors with a Vietnamese detail."""
        async with request.app.state.lock:
            try:
                return await call(request.app.state.session)
            except HTTPException:
                raise
            except UsageError as e:
                raise HTTPException(400, str(e)) from None
            except Exception as e:  # one bad turn must not break the next ones
                if is_quota_error(e):
                    raise HTTPException(503, QUOTA_MESSAGE) from None
                if isinstance(e, ModelReplyError):
                    raise HTTPException(503, MODEL_REPLY_MESSAGE) from None
                if server_dead(e):
                    raise HTTPException(503, "Server MCP đã dừng, khởi động lại api.py.") from None
                log_event("api_error", error_type=type(e).__name__, error=str(e)[:500])
                raise HTTPException(500, f"Lỗi khi xử lý lượt này ({type(e).__name__}).") from None

    @app.get("/health")
    async def health():
        return {"ok": True, "demo": demo}

    @app.post("/turn")
    async def turn(request: Request, text: str = Form(...), file: UploadFile | None = File(None),
                   conversation_id: str | None = Form(None)):  # from the previous reply: continue that chat
        cap = settings.demo_max_turns_per_day
        if cap:
            day, n = request.app.state.turns
            n = n if day == date.today() else 0
            if n >= cap:
                raise HTTPException(429, f"Bản demo đã dùng hết {cap} lượt hỏi hôm nay, mời quay lại ngày mai.")
            request.app.state.turns = (date.today(), n + 1)
        upload = (await file.read(), Path(file.filename or "").suffix) if file is not None else None

        async def run(session):
            return (await session.start(text, user="web", upload=upload, conversation_id=conversation_id)).model_dump()

        return await guarded(request, run)

    @app.post("/resume")
    async def resume(request: Request, thread_id: str = Body(...), answer: dict = Body(...)):
        async def run(session):
            try:
                pending = await session.pending(thread_id)
            except UsageError as e:
                raise HTTPException(404, str(e)) from None
            if pending is None:
                raise HTTPException(409, "Lượt này không còn chờ gì.")
            return (await session.resume(thread_id, check_answer(pending, answer), user="web")).model_dump()

        return await guarded(request, run)

    @app.get("/entries")
    async def entries(request: Request, limit: int = Query(50, ge=1, le=50)):
        try:
            return await asyncio.to_thread(read_entries, settings, limit)
        except sqlite3.Error as e:
            log_event("api_error", error_type=type(e).__name__, error=str(e)[:500])
            raise HTTPException(503, "Chưa đọc được sổ, thử lại sau.") from None

    @app.get("/categories")
    async def categories(request: Request):
        async def run(session):
            return {"categories": await session.read_tool("list_categories", {})}

        return await guarded(request, run)

    return app


def main(argv: list[str] | None = None) -> None:
    import uvicorn

    p = argparse.ArgumentParser(prog="api", description="Backend web cho trợ lý kế toán.")
    p.add_argument("--demo", action="store_true", help="dùng sổ demo data/ledger_demo.db")
    args = p.parse_args(argv)
    s = Settings()
    if args.demo:
        s.database_path, s.checkpoint_path = Path("data/ledger_demo.db"), Path("data/checkpoints_demo.db")
        if not s.database_path.exists():
            print(DEMO_MISSING, file=sys.stderr)
            sys.exit(2)
    print("Đang nạp model quy định...", file=sys.stderr)
    uvicorn.run(create_app(s, demo=args.demo), host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
