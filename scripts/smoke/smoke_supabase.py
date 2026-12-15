"""Manual check of the Supabase FileStore with one fake invoice (MST 99...): upload, read back, extract via invoice-mcp.

    .\\.venv\\Scripts\\python -m scripts.smoke.smoke_supabase [--file data/synth_invoices/xml/INV-0003.xml]

Needs SUPABASE_URL, SUPABASE_KEY in .env and a private bucket (SUPABASE_BUCKET, default "invoices").
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from contextlib import AsyncExitStack
from pathlib import Path

from agent.mcp_client import call_tool, open_tools
from config import Settings
from core.errors import DomainError
from core.file_store import make_file_store


async def run(path: Path) -> int:
    s = Settings()
    s.file_store = "supabase"
    if not (s.supabase_url and s.supabase_key):
        print("Thiếu SUPABASE_URL/SUPABASE_KEY trong .env.", file=sys.stderr)
        return 2
    data = path.read_bytes()
    try:
        store = make_file_store(s)
        uri = store.save(data, path.suffix.lower())
        same = store.read(uri) == data
    except DomainError as e:
        print(f"{e.code}: {e} (bucket '{s.supabase_bucket}' đã tạo, để private chưa?)", file=sys.stderr)
        return 1
    print(f"upload + đọc lại: {'KHỚP byte' if same else 'LỆCH byte'} ({uri[:20]}...)")
    async with AsyncExitStack() as stack:
        tools = await open_tools(stack, ["invoice"], s)
        out = await call_tool(tools["extract_invoice"], {"file_uri": uri})
    print("extract_invoice qua invoice-mcp:", "OK" if isinstance(out, dict) and out.get("invoice") else out)
    return 0 if same else 1


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--file", type=Path, default=Path("data/synth_invoices/xml/INV-0003.xml"))
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(run(p.parse_args().file)))


if __name__ == "__main__":
    main()
