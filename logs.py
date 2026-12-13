import json
import logging
import os
import sqlite3
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.fastmcp.exceptions import ToolError

from core.errors import DomainError
from observability import redact_pii

SERVICE = os.getenv("SERVICE_NAME", "agent")
LOG_DIR = Path(os.getenv("LOG_DIR", "logs"))

turn_id_var: ContextVar[str | None] = ContextVar("turn_id", default=None)
thread_id_var: ContextVar[str | None] = ContextVar("thread_id", default=None)


def _build_logger() -> logging.Logger:
    logger = logging.getLogger("progress")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    # Reload-safe: avoid duplicate handlers when module is reloaded.
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    formatter = logging.Formatter("%(message)s")

    stream_handler = logging.StreamHandler(sys.stderr)
    stream_handler.setLevel(os.getenv("LOG_STDERR_LEVEL", "INFO"))
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(LOG_DIR / f"{SERVICE}.jsonl", encoding="utf-8")
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    return logger


_logger = _build_logger()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def log_event(event: str, **fields) -> None:
    payload = {
        "ts": _now_iso(),
        "service": SERVICE,
        "turn_id": turn_id_var.get(),
        "thread_id": thread_id_var.get(),
        "event": event,
        **redact_pii(fields),
    }
    _logger.info(json.dumps(payload, ensure_ascii=False, default=str))


def ms_since(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


@contextmanager
def tool_log(tool: str, **args):
    t0 = time.perf_counter()
    log_event("tool_start", tool=tool, **args)
    try:
        yield
        log_event("tool_end", tool=tool, ms=ms_since(t0))
    except DomainError as e:
        log_event("tool_error", tool=tool, ms=ms_since(t0), code=e.code, error=str(e))
        raise ToolError(f"{e.code}: {e}") from e
    except sqlite3.OperationalError as e:  # locked/busy/IO: the graph's RetryPolicy retries DB_ERROR
        log_event("tool_error", tool=tool, ms=ms_since(t0), code="DB_ERROR", error=str(e))
        raise ToolError(f"DB_ERROR: {e}") from e
    except Exception as e:
        log_event("tool_error", tool=tool, ms=ms_since(t0), error=str(e))
        raise


async def log_tool_calls(request, handler):
    tool = getattr(request, "name", "unknown")
    args = getattr(request, "args", {})
    server_name = getattr(request, "server_name", None)
    t0 = time.perf_counter()
    log_event("tool_call", tool=tool, server_name=server_name, args=args)
    try:
        result = await handler(request)
        log_event("tool_end", tool=tool, server_name=server_name, ms=ms_since(t0))
        return result
    except DomainError as e:
        log_event(
            "tool_error",
            tool=tool,
            server_name=server_name,
            ms=ms_since(t0),
            code=e.code,
            error=str(e),
        )
        raise ToolError(f"{e.code}: {e}") from e
    except Exception as e:
        log_event(
            "tool_error",
            tool=tool,
            server_name=server_name,
            ms=ms_since(t0),
            error=str(e),
        )
        raise
