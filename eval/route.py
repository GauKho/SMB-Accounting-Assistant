"""Routing eval: parse_intent alone (one LLM call per question, no tools run), over regulation and ledger questions.

A regulation question (it has expected_doc or out_of_scope) is right when routed to hoi_quy_dinh; an out-of-scope
one is right as hoi_quy_dinh or ngoai_pham_vi (search_rules then refuses). A ledger question (it has expected_sql)
is right when routed to truy_van_tu_do or truy_van_tong_hop; to_gen_sql is the share routed to truy_van_tu_do,
the E3 "routed" figure.
"""

from __future__ import annotations

import asyncio

from agent.session import is_quota_error

RULES_INTENT = "hoi_quy_dinh"
LEDGER_INTENTS = frozenset({"truy_van_tu_do", "truy_van_tong_hop"})


def group_of(q: dict) -> str:
    return "ledger" if "expected_sql" in q else "rules"


def is_right(q: dict, intent: str | None) -> bool:
    if group_of(q) == "ledger":
        return intent in LEDGER_INTENTS
    if q.get("out_of_scope"):
        return intent in (RULES_INTENT, "ngoai_pham_vi")
    return intent == RULES_INTENT


async def run_route_eval(brain, questions: list[dict], concurrency: int = 4,
                         on_record=None) -> tuple[list[dict], str | None]:
    sem, stopped = asyncio.Semaphore(concurrency), []

    async def one(q: dict) -> dict | None:
        async with sem:
            if stopped:
                return None
            rec = {"id": q["id"], "group": group_of(q), "loai": q.get("loai") or q.get("kind"), "intent": None,
                   "error_code": None}
            try:
                rec["intent"] = (await brain.parse_intent(q["question"])).intent
            except Exception as e:
                if is_quota_error(e):
                    stopped.append("quota")
                    return None
                rec["error_code"] = f"EXC:{type(e).__name__}"
            rec["ok"] = is_right(q, rec["intent"])
            if on_record:
                on_record(rec)
            return rec

    records = [r for r in await asyncio.gather(*(one(q) for q in questions)) if r is not None]
    return records, (stopped[0] if stopped else None)


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def summarize_route(records: list[dict]) -> dict:
    out = {}
    for key in sorted({(r["group"], r["loai"] or "-") for r in records}):
        rs = [r for r in records if (r["group"], r["loai"] or "-") == key]
        by_q: dict = {}
        for r in rs:
            by_q.setdefault(r["id"], []).append(r["ok"])
        k = min(len(v) for v in by_q.values())
        intents: dict = {}
        for r in rs:
            intents[r["intent"] or r["error_code"]] = intents.get(r["intent"] or r["error_code"], 0) + 1
        out[f"{key[0]}/{key[1]}"] = {
            "n": len(rs), "ok": _mean([float(r["ok"]) for r in rs]),
            "to_gen_sql": _mean([float(r["intent"] == "truy_van_tu_do") for r in rs]) if key[0] == "ledger" else None,
            "k": k, "pass_all_k": _mean([float(all(v[:k])) for v in by_q.values()]),
            "intents": dict(sorted(intents.items(), key=lambda kv: -kv[1])),
        }
    return out
