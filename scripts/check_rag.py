"""Check Phase 1 RAG retrieval against a question set (scaffold).

Loads questions from JSONL and runs them against search_rules (direct) or an MCP server.
No automatic dataset/model download. Fails clearly on missing inputs or runtime errors.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any


def _fail(message: str, exit_code: int = 1) -> "None":
    _echo(f"ERROR: {message}", err=True)
    raise SystemExit(exit_code)


def _echo(message: Any = "", *, err: bool = False) -> None:
    """Print safely on legacy/restrictive console encodings."""
    stream = sys.stderr if err else sys.stdout
    text = str(message)
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        safe = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
    except (LookupError, UnicodeError):
        safe = text.encode("ascii", errors="replace").decode("ascii")
    try:
        print(safe, file=stream)
    except UnicodeEncodeError:
        print(text.encode("ascii", errors="backslashreplace").decode("ascii"), file=stream)


def _load_questions(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        _fail(f"questions file is missing: {path}")
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            _fail(f"invalid JSON in questions file {path} line {line_no}: {exc}")
        if not isinstance(row, dict):
            _fail(f"question row must be a JSON object at {path} line {line_no}")
        question = row.get("question")
        if not isinstance(question, str) or not question.strip():
            _fail(f"question row missing non-empty 'question' at {path} line {line_no}")
        rows.append(row)
    if not rows:
        _fail(f"questions file is empty: {path}")
    return rows


def _resolve_search_rules():
    """Lazily import search_rules for direct mode."""
    try:
        from servers.regulation import search_rules  # type: ignore
    except Exception as exc:
        _fail(
            "direct mode could not import servers.regulation.search_rules "
            f"({exc}). Ensure Task 5 server exists and dependencies are installed."
        )

    fn = getattr(search_rules, "fn", None) or getattr(search_rules, "func", None) or search_rules
    if not callable(fn):
        _fail("servers.regulation.search_rules is not callable")
    return fn


def _call_direct(fn: Any, *, question: str, top_k: int) -> Any:
    try:
        result = fn(query=question, top_k=top_k)
    except TypeError:
        # Fallback for alternate signatures.
        result = fn(question, top_k)
    if asyncio.iscoroutine(result):
        return asyncio.run(result)
    return result


def _field(value: Any, name: str, default: Any = None) -> Any:
    """Read a field from LangChain/MCP objects or plain dictionaries."""
    if value is None:
        return default
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _decode_mcp_text_block(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Decode one FastMCP/LangChain text content block containing JSON."""
    raw = item.get("text")
    if not isinstance(raw, str):
        raise ValueError("MCP type='text' content block requires a string 'text' field")
    if raw.strip() == "NO_RESULT":
        raise ValueError("NO_RESULT")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "MCP type='text' content block does not contain valid JSON search results "
            f"({exc.msg}; line {exc.lineno}, column {exc.colno}); raw content preserved in raw_content"
        ) from exc
    return _normalize_results(parsed)


def _normalize_results(result: Any) -> list[dict[str, Any]]:
    if result is None:
        return []

    # FastMCP/LangChain tools return content blocks rather than ready-made hits.
    # `a.ainvoke(...)` commonly returns [{"type": "text", "text": "{...}"}, ...],
    # and FastMCP list[dict] output puts one hit (or a JSON list) in each block.
    if isinstance(result, list):
        out: list[dict[str, Any]] = []
        for item in result:
            if isinstance(item, dict) and item.get("type") == "text":
                out.extend(_decode_mcp_text_block(item))
            elif isinstance(item, dict):
                out.append(item)
            else:
                out.append({"value": item})
        return out

    if isinstance(result, dict):
        if result.get("type") == "text":
            return _decode_mcp_text_block(result)
        # Some implementations may wrap results. FastMCP uses `result` for a
        # single structured return value; FastMCP list[dict] uses `result` list.
        for key in ("results", "items", "data", "result"):
            value = result.get(key)
            if isinstance(value, (list, dict)):
                return _normalize_results(value)
        return [result]

    # LangChain ToolMessage (or compatible) returns content + optional artifact.
    artifact = _field(result, "artifact")
    structured_content = _field(artifact, "structured_content") if artifact is not None else None
    if structured_content is not None:
        return _normalize_results(structured_content)
    content = _field(result, "content")
    if content is not None:
        return _normalize_results(content)
    if isinstance(result, str):
        return [{"value": result}]
    return [{"value": str(result)}]


def _json_safe_raw_content(value: Any) -> Any:
    """Keep raw conversion input in JSONL when possible; fall back to repr."""
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except (TypeError, ValueError, OverflowError):
        return repr(value)


def _run_direct(questions: list[dict[str, Any]], *, top_k: int, limit: int | None) -> list[dict[str, Any]]:
    fn = _resolve_search_rules()
    selected = questions[:limit] if limit is not None else questions
    records: list[dict[str, Any]] = []
    for idx, row in enumerate(selected, start=1):
        question = row["question"]
        record: dict[str, Any] = {
            "index": idx,
            "question": question,
            "mode": "direct",
        }
        # Carry through useful metadata if present.
        for key in ("id", "expected_doc", "expected_dieu", "out_of_scope", "notes"):
            if key in row:
                record[key] = row[key]
        result: Any = None
        result_received = False
        try:
            result = _call_direct(fn, question=question, top_k=top_k)
            result_received = True
            items = _normalize_results(result)
            record["status"] = "ok"
            record["result_count"] = len(items)
            record["results"] = items
        except Exception as exc:
            message = str(exc)
            # Treat explicit NO_RESULT as a structured no-result outcome, not a crash.
            if "NO_RESULT" in message:
                record["status"] = "no_result"
                record["result_count"] = 0
                record["results"] = []
                record["error"] = message
            else:
                record["status"] = "error"
                record["result_count"] = 0
                record["results"] = []
                record["error"] = message
                if result_received:
                    record["raw_content"] = _json_safe_raw_content(result)
        records.append(record)
        _print_record(record)
    return records


async def _run_mcp_async(questions: list[dict[str, Any]], *, top_k: int, limit: int | None) -> list[dict[str, Any]]:
    try:
        from contextlib import AsyncExitStack

        from langchain_mcp_adapters.client import MultiServerMCPClient
        from langchain_mcp_adapters.tools import load_mcp_tools
    except Exception as exc:
        _fail(
            "mcp mode requires MCP client dependencies (langchain_mcp_adapters) "
            f"and a runnable regulation MCP server: {exc}"
        )

    command = os.environ.get("REGULATION_MCP_COMMAND", sys.executable)
    args_env = os.environ.get("REGULATION_MCP_ARGS")
    if args_env:
        server_args = args_env.split()
    else:
        server_args = ["-m", "servers.regulation"]

    client = MultiServerMCPClient(
        {
            "regulation": {
                "transport": "stdio",
                "command": command,
                "args": server_args,
                "env": {**os.environ},
            }
        }
    )

    selected = questions[:limit] if limit is not None else questions
    records: list[dict[str, Any]] = []

    async with AsyncExitStack() as stack:
        session = await stack.enter_async_context(client.session("regulation"))
        tools = await load_mcp_tools(
            session,
            server_name="regulation",
            handle_tool_errors=False,
        )
        tool = next((t for t in tools if t.name == "search_rules"), None)
        if tool is None:
            available = ", ".join(t.name for t in tools)
            _fail(f"regulation MCP server does not expose 'search_rules' tool (available: {available})")

        for idx, row in enumerate(selected, start=1):
            question = row["question"]
            record: dict[str, Any] = {
                "index": idx,
                "question": question,
                "mode": "mcp",
            }
            for key in ("id", "expected_doc", "expected_dieu", "out_of_scope", "notes"):
                if key in row:
                    record[key] = row[key]
            result: Any = None
            result_received = False
            try:
                result = await tool.ainvoke({"query": question, "top_k": top_k})
                result_received = True
                items = _normalize_results(result)
                record["status"] = "ok"
                record["result_count"] = len(items)
                record["results"] = items
            except Exception as exc:
                message = str(exc)
                if "NO_RESULT" in message:
                    record["status"] = "no_result"
                    record["result_count"] = 0
                    record["results"] = []
                    record["error"] = message
                else:
                    record["status"] = "error"
                    record["result_count"] = 0
                    record["results"] = []
                    record["error"] = message
                    if result_received:
                        record["raw_content"] = _json_safe_raw_content(result)
            records.append(record)
            _print_record(record)

    return records


def _print_record(record: dict[str, Any]) -> None:
    status = record["status"]
    idx = record["index"]
    question = record["question"]
    count = record.get("result_count", 0)
    if status == "ok":
        _echo(f"[{idx}] ok ({count} results): {question}")
    elif status == "no_result":
        _echo(f"[{idx}] no_result: {question}")
    else:
        _echo(f"[{idx}] error: {question} :: {record.get('error', '')}", err=True)


def _summarize(records: list[dict[str, Any]], *, questions_path: Path, mode: str) -> dict[str, Any]:
    in_scope = [r for r in records if not r.get("out_of_scope")]
    out_scope = [r for r in records if r.get("out_of_scope")]
    return {
        "questions": str(questions_path),
        "mode": mode,
        "total": len(records),
        "ok": sum(1 for r in records if r["status"] == "ok"),
        "no_result": sum(1 for r in records if r["status"] == "no_result"),
        "errors": sum(1 for r in records if r["status"] == "error"),
        "in_scope": sum(1 for r in in_scope),
        "hit": sum(1 for r in in_scope if _is_hit(r)),
        "out_of_scope": len(out_scope),
        "no_result_ok": sum(1 for r in out_scope if r["status"] == "no_result"),
    }


def _is_hit(record: dict[str, Any]) -> bool:
    """Any returned chunk is from the expected document and Điều (or Phụ lục)."""
    want = (record.get("expected_doc"), record.get("expected_dieu"))
    return None not in want and any((h.get("van_ban"), h.get("dieu")) == want for h in record.get("results") or [])


def run(args: argparse.Namespace) -> int:
    questions_path = Path(args.questions)
    questions = _load_questions(questions_path)

    if args.limit is not None:
        if args.limit < 0:
            _fail("--limit must be >= 0")

    top_k = args.top_k
    if top_k <= 0:
        _fail("--top-k must be > 0")

    selected = questions[: args.limit] if args.limit is not None else questions
    if not selected:
        _fail("no questions to run after applying --limit filter")

    if args.mode == "direct":
        records = _run_direct(selected, top_k=top_k, limit=None)
    elif args.mode == "mcp":
        records = asyncio.run(_run_mcp_async(selected, top_k=top_k, limit=None))
    else:
        _fail(f"unsupported mode: {args.mode}")
        records = []  # unreachable

    summary = _summarize(records, questions_path=questions_path, mode=args.mode)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as fh:
            for item in records:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")
            fh.write(json.dumps({"summary": summary}, ensure_ascii=False) + "\n")
        _echo(f"Wrote results: {out_path}")

    _echo(json.dumps(summary, ensure_ascii=False))

    # Errors are failures; no_result is an expected outcome for out-of-scope questions.
    return 1 if summary["errors"] > 0 else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run Phase 1 RAG retrieval checks against a JSONL question set. "
            "Modes: direct (import servers.regulation.search_rules) or mcp (stdio MCP)."
        )
    )
    parser.add_argument(
        "--questions",
        required=True,
        help="Path to JSONL question set (one object per line with a 'question' field).",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Optional JSONL output path for per-question results and summary.",
    )
    parser.add_argument(
        "--mode",
        choices=["direct", "mcp"],
        default="direct",
        help="How to call search_rules: direct import or MCP stdio client (default: direct).",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="Number of results to request per question (default: 5).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max number of questions to run.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
