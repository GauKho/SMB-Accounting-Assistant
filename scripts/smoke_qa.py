"""Ask the real agent (real LLM, real MCP servers) the questions in eval/qa_smoke.jsonl over the demo ledger.

    .\\.venv\\Scripts\\python -m scripts.seed_ledger
    .\\.venv\\Scripts\\python -m scripts.smoke_qa [--questions eval/qa_smoke.jsonl]

Each line: {"id", "kind", "question", "expected_tools": [...], "expected_sql": "...?"}. In expected_sql the
names :month_start :month_end :last_month_start :last_month_end :today are filled from today's date.
"""

from __future__ import annotations

import argparse
import asyncio
import calendar
import json
import os
import re
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

os.environ.setdefault("LOG_STDERR_LEVEL", "WARNING")

from agent.qa import _NUMBER_RE, _digits  # noqa: E402

PARAMS = ("month_start", "month_end", "last_month_start", "last_month_end", "today")


def load_questions(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def fill_params(sql: str, today: date) -> tuple[str, dict]:
    month_start = today.replace(day=1)
    last_end = month_start - timedelta(days=1)
    values = {
        "month_start": month_start,
        "month_end": today.replace(day=calendar.monthrange(today.year, today.month)[1]),
        "last_month_start": last_end.replace(day=1),
        "last_month_end": last_end,
        "today": today,
    }
    used = set(re.findall(r":(\w+)", sql))
    return sql, {k: v.isoformat() for k, v in values.items() if k in used}


def _vnd(n: int) -> str:
    return f"{n:,}".replace(",", ".") + " ₫"


async def run(questions: list[dict], db: Path) -> None:
    from agent.session import AgentSession, ignore_close_errors
    from config import Settings

    ignore_close_errors()
    s = Settings()
    s.database_path, s.checkpoint_path = db, Path("data/checkpoints_demo.db")
    tools_ok = sql_ok = sql_n = 0
    async with AgentSession(s, servers=["invoice", "ledger", "regulation"], tag="smoke_qa") as session:
        for q in questions:
            r = await session.start(q["question"], user="smoke_qa")
            reply = r.reply or json.dumps(r.pending, ensure_ascii=False)
            ok = set(q["expected_tools"]) <= set(r.tools_used) and (q["expected_tools"] or not r.tools_used)
            tools_ok += bool(ok)
            print(f"\n[{q['id']}] {q['question']}\n{reply}\n  tool: {', '.join(r.tools_used) or '-'} → "
                  f"{'OK' if ok else 'THIẾU tool (cần ' + ', '.join(q['expected_tools']) + ')'}"
                  + (f"\n  trace: {r.trace_url}" if r.trace_url else ""))
            if q.get("expected_sql"):
                sql, params = fill_params(q["expected_sql"], date.today())
                with sqlite3.connect(db) as conn:
                    answer = int(conn.execute(sql, params).fetchone()[0] or 0)
                hit = str(answer) in {_digits(t) for t in _NUMBER_RE.findall(reply)} or (answer < 1000 and str(answer) in reply)
                sql_n += 1
                sql_ok += hit
                print(f"  đáp án SQL: {_vnd(answer) if answer >= 1000 else answer} → {'KHỚP' if hit else 'KHÔNG KHỚP'}")
    print(f"\nĐúng tool: {tools_ok}/{len(questions)} | Khớp số liệu: {sql_ok}/{sql_n}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Smoke test hỏi đáp với LLM thật trên sổ demo.")
    p.add_argument("--questions", type=Path, default=Path("eval/qa_smoke.jsonl"))
    p.add_argument("--db", type=Path, default=Path("data/ledger_demo.db"))
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if not a.db.exists():
        print("Chưa có sổ demo. Chạy: .\\.venv\\Scripts\\python -m scripts.seed_ledger", file=sys.stderr)
        sys.exit(2)
    asyncio.run(run(load_questions(a.questions), a.db))


if __name__ == "__main__":
    main()
