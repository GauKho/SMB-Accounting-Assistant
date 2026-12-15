"""Smoke check of the MCP stdio pattern: start scripts.smoke.smoke_mcp_server, call ping once, print the result.

    .\\.venv\\Scripts\\python -m scripts.smoke.smoke_mcp_client
"""

import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack

from dotenv import load_dotenv
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

from logs import log_tool_calls


def _build_smoke_client() -> MultiServerMCPClient:
    return MultiServerMCPClient(
        {
            "smoke": {
                "transport": "stdio",
                "command": sys.executable,
                "args": ["-m", "scripts.smoke.smoke_mcp_server"],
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


def _render_result(result) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, list):
        texts = []
        for item in result:
            if isinstance(item, dict) and "text" in item:
                texts.append(item["text"])
            else:
                texts.append(json.dumps(item, ensure_ascii=False, default=str))
        if texts:
            return "\n".join(texts)
    return json.dumps(result, ensure_ascii=False, default=str)


def main() -> None:
    load_dotenv()
    try:
        result = asyncio.run(run_smoke())
    except Exception as exc:
        print(f"smoke_mcp_client error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    print(_render_result(result))


if __name__ == "__main__":
    main()
