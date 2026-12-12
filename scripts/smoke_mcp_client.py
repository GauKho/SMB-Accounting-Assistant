import asyncio
import json
import sys

from dotenv import load_dotenv

from agent.mcp_client import run_smoke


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
