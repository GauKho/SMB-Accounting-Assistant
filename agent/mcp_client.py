import json
import os
import re
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp.client.stdio import get_default_environment as _mcp_safe_env

from config import Settings
from logs import log_tool_calls

_ERROR_CODE_RE = re.compile(r"\b([A-Z][A-Z0-9_]{2,}):")

REPO = Path(__file__).resolve().parents[1]

# Tham nghiep phap chung cua invoice va ledger (spec A.14, Phase 2a).
_THRESHOLD_KEYS = (
    "conf_min",
    "auto_limit_vnd",
    "intent_min_conf",
    "max_clarify",
    "max_edit",
    "line_tolerance_vnd",
    "vat_tolerance_vnd",
    "invoice_max_age_days",
    "max_file_mb",
    "pdf_max_pages",
    "shop_tax_id",
)


def get_default_environment() -> dict[str, str]:
    """Safe subset only (PATH, SYSTEMROOT, ...): servers must not inherit API keys (spec 4.3).

    LOG_DIR is passed through so server logs land next to the agent's.
    """
    env = _mcp_safe_env()
    if os.environ.get("LOG_DIR"):
        env["LOG_DIR"] = os.environ["LOG_DIR"]
    return env


def server_env(name: str, settings: Settings) -> dict[str, str]:
    """Bien moi tran cho server stdio `<name>`: duong dan kho luu tru + cac nguong luat.

    invoice: FILES_DIR. ledger: DATABASE_PATH.
    Het 11 nguong luat duoc truyen ve nhu chuoi de tien trinh con doc lai qua Settings(_env_file=None).
    """
    env: dict[str, str] = {}
    if name == "invoice":
        env["FILES_DIR"] = str(Path(settings.files_dir).resolve())  # relative = agent's cwd
        env["FILE_STORE"] = settings.file_store
        env["VLM_MODEL"], env["VLM_DEVICE"] = settings.vlm_model, settings.vlm_device
        if settings.file_store == "supabase":  # the key goes only to the server that reads files
            env.update(SUPABASE_URL=settings.supabase_url, SUPABASE_KEY=settings.supabase_key,
                       SUPABASE_BUCKET=settings.supabase_bucket)
    elif name == "regulation":
        env["RAG_DEVICE"] = settings.rag_device
    elif name == "ledger":
        env["DATABASE_PATH"] = str(Path(settings.database_path).resolve())
    for key in _THRESHOLD_KEYS:
        env[key] = str(getattr(settings, key))
    # Servers share the agent's console: only warnings there, full logs in LOG_DIR.
    env["LOG_STDERR_LEVEL"] = "WARNING"
    return env


async def open_tools(
    stack: AsyncExitStack, names: list[str], settings: Settings
) -> dict[str, BaseTool]:
    """Mo tung session stdio tai server `python -m servers.<name>` (cwd = repo root)

    va tra dict tool ten -> BaseTool, vi du `{'extract_invoice': tool, 'validate_invoice': tool}`.
    """
    client = MultiServerMCPClient(
        {
            name: {
                "transport": "stdio",
                "command": sys.executable,
                "args": ["-m", f"servers.{name}"],
                "cwd": str(REPO),
                "env": get_default_environment()
                | {"SERVICE_NAME": f"{name}-mcp", "PYTHONPATH": str(REPO)}
                | server_env(name, settings),
            }
            for name in names
        }
    )
    tools: dict[str, BaseTool] = {}
    for name in names:
        session = await stack.enter_async_context(client.session(name))
        loaded = await load_mcp_tools(
            session,
            server_name=name,
            handle_tool_errors=False,
            tool_interceptors=[log_tool_calls],
        )
        for tool in loaded:
            tools[tool.name] = tool
    return tools


READ_TOOL_NAMES = frozenset({"query_summary", "list_entries", "list_categories", "search_rules"})


def qa_tools(tools: dict[str, BaseTool]) -> list[BaseTool]:
    """Read-only tools for qa_agent; a tool error becomes a ToolMessage the model reads, not an exception."""
    return [t.model_copy(update={"handle_tool_error": True}) for name, t in tools.items() if name in READ_TOOL_NAMES]


async def call_tool(tool: BaseTool, args: dict) -> Any:
    """Invoke an MCP tool and return its structured result as plain Python.

    FastMCP wraps non-object returns (lists, str) as {"result": ...}; that wrapper is removed.
    Plain `dict` returns carry no structured content, only one JSON text block.
    Tool errors propagate as exceptions; read the code with tool_error_code().
    """
    msg = await tool.ainvoke({"name": tool.name, "args": args, "id": "call", "type": "tool_call"})
    data = (msg.artifact or {}).get("structured_content")
    if data is None:
        return json.loads(msg.content[0]["text"])
    if isinstance(data, dict) and set(data) == {"result"}:
        return data["result"]
    return data


def tool_error_code(exc: Exception) -> str:
    """Ma loi `ABC_DEF` dau tien cua thong diep ToolException.

    LangChain bung loi server thanh `"Error executing tool <name>: <code>: <msg>"`,
    nen tim ma hoa (`AAA_BBB:`) o dau tien trong thong diep.
    Vi `ToolException("FILE_NOT_ALLOWED: ...")` -> `"FILE_NOT_ALLOWED"`.
    """
    m = _ERROR_CODE_RE.search(str(exc))
    if m:
        return m.group(1)
    return str(exc).split(":", 1)[0].strip()


def _build_smoke_client() -> MultiServerMCPClient:
    return MultiServerMCPClient(
        {
            "smoke": {
                "transport": "stdio",
                "command": sys.executable,
                "args": ["-m", "scripts.smoke_mcp_server"],
                "env": {**os.environ, "SERVICE_NAME": "smoke-mcp"},
            }
        }
    )


async def run_smoke(message: str = "hello") -> dict:
    client = _build_smoke_client()
    async with AsyncExitStack() as stack:
        session = await stack.enter_async_context(client.session("smoke"))
        tools = await load_mcp_tools(
            session,
            server_name="smoke",
            handle_tool_errors=False,
            tool_interceptors=[log_tool_calls],
        )
        ping = next(tool for tool in tools if tool.name == "ping")
        result = await ping.ainvoke({"message": message})
        return result
