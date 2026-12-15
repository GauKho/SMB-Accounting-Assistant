"""Ask the real agent (real LLM, real MCP servers) the questions in eval/qa_smoke.jsonl over the demo ledger.

    .\\.venv\\Scripts\\python -m scripts.seed_ledger
    .\\.venv\\Scripts\\python -m scripts.smoke.smoke_qa [--questions eval/qa_smoke.jsonl]

Each line: {"id", "kind", "question", "expected_tools": [...], "expected_sql": "...?"}. In expected_sql the
names in PARAMS (:month_start, :last_quarter_end, :today...) are filled from today's date.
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

CHECKPOINT_PATH = Path("data/checkpoints_smoke.db")  # not the demo page's checkpoints_demo.db

from agent.qa import _NUMBER_RE, _digits  # noqa: E402

PARAMS = ("month_start", "month_end", "last_month_start", "last_month_end", "today", "year_start",
          "quarter_start", "quarter_end", "last_quarter_start", "last_quarter_end")


def load_questions(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def fill_params(sql: str, today: date) -> tuple[str, dict]:
    month_start = today.replace(day=1)
    last_end = month_start - timedelta(days=1)
    quarter_start = today.replace(month=(today.month - 1) // 3 * 3 + 1, day=1)
    q_end_month = quarter_start.month + 2
    last_q_end = quarter_start - timedelta(days=1)
    values = {
        "month_start": month_start,
        "month_end": today.replace(day=calendar.monthrange(today.year, today.month)[1]),
        "last_month_start": last_end.replace(day=1),
        "last_month_end": last_end,
        "today": today,
        "year_start": today.replace(month=1, day=1),
        "quarter_start": quarter_start,
        "quarter_end": quarter_start.replace(month=q_end_month, day=calendar.monthrange(today.year, q_end_month)[1]),
        "last_quarter_start": last_q_end.replace(month=last_q_end.month - 2, day=1),
        "last_quarter_end": last_q_end,
    }
    used = set(re.findall(r":(\w+)", sql))
    return sql, {k: v.isoformat() for k, v in values.items() if k in used}


def _vnd(n: int) -> str:
    return f"{n:,}".replace(",", ".") + " ₫"


async def ask_all(session, questions: list[dict], db: Path, today: date, write=print) -> dict:
    """Ask each question; one failing question is reported and skipped, a 429 quota stops the run."""
    from agent.session import QUOTA_MESSAGE, is_quota_error

    counts = {"asked": 0, "tools_ok": 0, "sql_ok": 0, "sql_n": 0}
    for q in questions:
        counts["asked"] += 1
        try:
            r = await session.start(q["question"], user="smoke_qa")
        except Exception as e:
            if is_quota_error(e):
                write(f"\n[{q['id']}] {QUOTA_MESSAGE} Dừng ở đây.")
                break
            write(f"\n[{q['id']}] {q['question']}\n  LỖI ({type(e).__name__}), bỏ qua câu này.")
            continue
        reply = r.reply or json.dumps(r.pending, ensure_ascii=False)
        ok = set(q["expected_tools"]) <= set(r.tools_used) and (q["expected_tools"] or not r.tools_used)
        counts["tools_ok"] += bool(ok)
        write(f"\n[{q['id']}] {q['question']}\n{reply}\n  tool: {', '.join(r.tools_used) or '-'} → "
              f"{'OK' if ok else 'THIẾU tool (cần ' + ', '.join(q['expected_tools']) + ')'}"
              + (f"\n  trace: {r.trace_url}" if r.trace_url else ""))
        if q.get("expected_sql"):
            sql, params = fill_params(q["expected_sql"], today)
            with sqlite3.connect(db) as conn:
                answer = int(conn.execute(sql, params).fetchone()[0] or 0)
            hit = str(answer) in {_digits(t) for t in _NUMBER_RE.findall(reply)} or (answer < 1000 and str(answer) in reply)
            counts["sql_n"] += 1
            counts["sql_ok"] += hit
            write(f"  đáp án SQL: {_vnd(answer) if answer >= 1000 else answer} → {'KHỚP' if hit else 'KHÔNG KHỚP'}")
    return counts


async def run(questions: list[dict], db: Path) -> None:
    from agent.session import AgentSession, ignore_close_errors
    from config import Settings

    ignore_close_errors()
    s = Settings()
    s.database_path, s.checkpoint_path = db, CHECKPOINT_PATH
    async with AgentSession(s, servers=["invoice", "ledger", "regulation"], tag="smoke_qa") as session:
        c = await ask_all(session, questions, db, date.today())
    print(f"\nĐã hỏi {c['asked']}/{len(questions)} câu | Đúng tool: {c['tools_ok']}/{c['asked']} | "
          f"Khớp số liệu: {c['sql_ok']}/{c['sql_n']}")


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
