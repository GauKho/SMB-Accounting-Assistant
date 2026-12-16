"""E3: free questions through the real agent (gen_sql -> run_report), execution accuracy by result.

Match rule: same number of rows; every expected row's values are inside one result row (extra columns such as
a category name are fine); numbers compared after rounding to integers; `ordered` questions compare row by row.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from agent.session import is_quota_error
from scripts.smoke.smoke_qa import fill_params

SQL_MODES = {"S0_no_retry": 1, "S1_retry": 3}
REPORT_INTENT = "truy_van_tu_do"


def _norm(v):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return round(v)
    try:
        return round(float(v))
    except (TypeError, ValueError):
        return str(v).strip()


def _contains(got_row, exp_row) -> bool:
    pool = [_norm(v) for v in got_row]
    for v in (_norm(x) for x in exp_row):
        if v not in pool:
            return False
        pool.remove(v)
    return True


def result_match(got_rows: list[list], exp_rows: list[tuple], ordered: bool) -> bool:
    if len(got_rows) != len(exp_rows):
        return False
    if ordered:
        return all(_contains(g, e) for g, e in zip(got_rows, exp_rows))
    free = list(got_rows)
    for e in exp_rows:
        hit = next((g for g in free if _contains(g, e)), None)
        if hit is None:
            return False
        free.remove(hit)
    return True


def _intent(values: dict) -> str | None:
    cmd = values.get("command")
    return cmd.get("intent") if isinstance(cmd, dict) else getattr(cmd, "intent", None)


async def run_sql_eval(session, questions: list[dict], db: Path, today: date, mode: str,
                       on_record=None) -> tuple[list[dict], str | None]:
    session.s.sql_max_attempts = SQL_MODES[mode]
    records = []
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        for q in questions:
            sql, params = fill_params(q["expected_sql"], today)
            expected = conn.execute(sql, params).fetchall()
            rec = {"id": q["id"], "kind": q.get("kind"), "mode": mode, "routed": False, "intent": None, "attempts": 0,
                   "sql": None, "error_code": None, "match": False, "ms": None, "reply": None}
            try:
                r = await session.start(q["question"], user="eval_sql")
            except Exception as e:
                if is_quota_error(e):
                    return records, "quota"
                rec["error_code"] = f"EXC:{type(e).__name__}"
                records.append(rec)
                if on_record:
                    on_record(rec)
                continue
            values = (await session.app.aget_state({"configurable": {"thread_id": r.thread_id}})).values
            report = values.get("report") or {}
            rec.update(intent=_intent(values), attempts=values.get("sql_attempts") or 0, sql=values.get("sql"),
                       ms=r.ms, reply=r.reply, error_code=report.get("error_code"))
            rec["routed"] = rec["attempts"] > 0
            if rec["routed"] and "rows" in report:
                rec["match"] = result_match(report["rows"], expected, bool(q.get("ordered")))
            records.append(rec)
            if on_record:
                on_record(rec)
    return records, None


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def summarize_sql(records: list[dict]) -> dict:
    out = {}
    for mode in dict.fromkeys(r["mode"] for r in records):
        rs = [r for r in records if r["mode"] == mode]
        routed = [r for r in rs if r["routed"]]
        ms = sorted(r["ms"] for r in rs if r["ms"] is not None)
        errors: dict = {}
        for r in rs:
            if r["error_code"]:
                errors[r["error_code"]] = errors.get(r["error_code"], 0) + 1
        out[mode] = {
            "n": len(rs),
            "routed": _mean([float(r["routed"]) for r in rs]),
            "ex_acc": _mean([float(r["match"]) for r in rs]),
            "ex_acc_routed": _mean([float(r["match"]) for r in routed]),
            "mean_attempts": _mean([r["attempts"] for r in routed]),
            "errors": errors,
            "ms_mean": _mean(ms),
            "ms_p95": ms[min(len(ms) - 1, int(0.95 * len(ms)))] if ms else None,
        }
    return out
