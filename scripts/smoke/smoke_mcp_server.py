import os

os.environ.setdefault("SERVICE_NAME", "smoke-mcp")

from mcp.server.fastmcp import FastMCP

from logs import tool_log

mcp = FastMCP("smoke")


@mcp.tool()
def ping(message: str) -> dict:
    with tool_log("ping", message=message):
        return {"ok": True, "echo": message}


if __name__ == "__main__":
    mcp.run()
