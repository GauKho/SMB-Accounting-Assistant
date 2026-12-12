import os
import sys
from contextlib import AsyncExitStack

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

from logs import log_tool_calls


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
