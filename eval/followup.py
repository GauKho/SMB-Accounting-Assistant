"""Follow-up eval: chat memory's rewrite step (brain.condense) then parse_intent, two LLM calls per case, no tools.

A case is right when the rewritten question goes to an expected intent, names the expected periods (compared as
date ranges, so "tháng 11/2026" equals "tháng trước" in December 2026), contains every `must` text and none of the
`must_not` texts (case ignored). Topic changes (kind new_topic) check that nothing is carried over from the chat.
"""

from __future__ import annotations

import asyncio
from datetime import date

from agent.session import is_quota_error
from core.periods import normalize_period


def _ranges(phrases, today: date) -> set | None:
    out = set()
    for p in phrases:
        r = normalize_period(str(p), today)
        if r is None:
            return None  # a phrase the agent could not read counts as wrong
        out.add((r.date_from, r.date_to))
    return out


def score(case: dict, rewritten: str, intent: str | None, period_texts, today: date) -> dict:
    low = rewritten.lower()
    rec = {"intent_ok": intent in case["intents"],
           "must_ok": all(m.lower() in low for m in case["must"]),
           "must_not_ok": not any(m.lower() in low for m in case["must_not"])}
    if "periods" in case:
        rec["period_ok"] = _ranges(period_texts or [], today) == _ranges(case["periods"], today)
    rec["ok"] = all(v for k, v in rec.items() if k.endswith("_ok"))
    return rec


async def run_followup_eval(brain, cases: list[dict], today: date, concurrency: int = 4,
                            on_record=None) -> tuple[list[dict], str | None]:
    sem, stopped = asyncio.Semaphore(concurrency), []

    async def one(case: dict) -> dict | None:
        async with sem:
            if stopped:
                return None
            rec = {"id": case["id"], "kind": case["kind"], "question": case["question"], "rewritten": None,
                   "intent": None, "period_texts": None, "error_code": None, "ok": False}
            try:
                rec["rewritten"] = await brain.condense(case["history"], case["question"]) or case["question"]
                cmd = await brain.parse_intent(rec["rewritten"])
                rec["intent"], rec["period_texts"] = cmd.intent, cmd.slots.get("period_texts") or []
                rec |= score(case, rec["rewritten"], rec["intent"], rec["period_texts"], today)
            except Exception as e:
                if is_quota_error(e):
                    stopped.append("quota")
                    return None
                rec["error_code"] = f"EXC:{type(e).__name__}"
            if on_record:
                on_record(rec)
            return rec

    records = [r for r in await asyncio.gather(*(one(c) for c in cases)) if r is not None]
    return records, (stopped[0] if stopped else None)


def summarize_followup(records: list[dict]) -> dict:
    out = {}
    for kind in ["all", *sorted({r["kind"] for r in records})]:
        rs = [r for r in records if kind == "all" or r["kind"] == kind]
        by_q: dict = {}
        for r in rs:
            by_q.setdefault(r["id"], []).append(r["ok"])
        k = min(len(v) for v in by_q.values())

        def share(key):
            xs = [r[key] for r in rs if key in r]
            return sum(map(float, xs)) / len(xs) if xs else None

        out[kind] = {"n": len(rs), "ok": share("ok"), "intent_ok": share("intent_ok"), "period_ok": share("period_ok"),
                     "must_ok": share("must_ok"), "must_not_ok": share("must_not_ok"), "k": k,
                     "pass_all_k": sum(all(v[:k]) for v in by_q.values()) / len(by_q),
                     "errors": sum(1 for r in rs if r["error_code"])}
    return out
