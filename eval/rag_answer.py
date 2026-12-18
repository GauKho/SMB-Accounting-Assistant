"""Answer-level eval for regulation questions (step 0 of the Modular RAG plan): the real agent answers E1 questions.

Per answer: which articles it cites (parsed from the reply), which articles search_rules returned to it, and the
articles the question expects. Article keys are (document number, Điều), e.g. ("254", "16").

- cite_recall: share of expected articles cited.
- cite_precision: share of cited articles that are expected (strict: an extra but relevant article counts against).
- grounded: share of cited articles that search_rules returned in this turn (an article cited from nowhere is
  the worst error for this assistant).
- retr_recall: share of expected articles that search_rules returned, whatever the reply says; separates a
  retrieval miss (the agent's own queries) from an answer that drops what it had.
- ok: in scope, every expected article cited and nothing cited ungrounded; out of scope, no article cited.
- with_sources: share of runs that called search_rules where the model named at least one retrieved passage as
  a source (qa_agent then writes the "Căn cứ: ..." line); bad_sources: sources it named that were not retrieved.
"""

from __future__ import annotations

import re
import unicodedata

from agent.session import is_quota_error

# shortcut: a document is keyed by its leading number ("254", "91"), enough while the index holds documents with
# distinct numbers; key by number/year when two indexed documents share a number.
_DOC = re.compile(r"(?:Nghị\s+định|NĐ|Thông\s+tư|TT)(?:-[A-ZĐ]+)?\s+(?:số\s+)?(\d+)(?:/\d{4})?|(\d+)/\d{4}/(?:NĐ|TT)",
                  re.IGNORECASE)
_APPENDIX = re.compile(r"Phụ\s+lục(?:\s+([IVX]+)\b)?", re.IGNORECASE)
# "Mẫu số 04/SS-HĐĐT Phụ lục III", "01/TB-RSĐT Phụ lục IV" name a form, not a legal basis; "91/2026/TT-BTC" is no form
_FORM_BEFORE = re.compile(r"(?:Mẫu\s+(?:số\s+)?\S+|\b\d{2}/[A-ZĐ]\S*)\s*$", re.IGNORECASE)
_DIEU = re.compile(r"Điều\s+(\d+[a-z]?)((?:\s*(?:,|và|hoặc)\s*(?:Điều\s+)?\d+[a-z]?\b)*)", re.IGNORECASE)
_SEGMENT = re.compile(r"\n|(?<=[.;:!?])\s+(?=[A-ZĐ\-•])")


def doc_key(text: str | None) -> str | None:
    m = _DOC.search(unicodedata.normalize("NFC", text or ""))
    return (m.group(1) or m.group(2)) if m else None


def cited_articles(reply: str) -> set[tuple[str | None, str]]:
    """(document number, Điều) cited in a reply. An Điều takes the nearest document named in the same sentence,
    before ("Nghị định 254 (Điều 3)") or after ("Điều 3 Nghị định 254"), the one after on a tie; else the last
    document named earlier in the reply; None if none."""
    text = unicodedata.normalize("NFC", reply or "")
    out: set = set()
    last_doc = None
    for seg in _SEGMENT.split(text):
        docs = [(m.start(), m.end(), m.group(1) or m.group(2)) for m in _DOC.finditer(seg)]
        refs = [(m, [m.group(1)] + re.findall(r"\d+[a-z]?", m.group(2) or "")) for m in _DIEU.finditer(seg)]
        refs += [(m, ["Phụ lục" + (f" {m.group(1).upper()}" if m.group(1) else "")]) for m in _APPENDIX.finditer(seg)
                 if not _FORM_BEFORE.search(seg[:m.start()])]
        for m, nums in refs:
            near = [(start - m.end() if start >= m.end() else m.start() - end + 0.5, d) for start, end, d in docs]
            doc = min(near)[1] if near else last_doc
            for n in nums:
                out.add((doc, n))
        if docs:
            last_doc = docs[-1][2]
    return out


def _expected(q: dict) -> set[tuple[str, str]]:
    pairs = [(q["expected_doc"], q["expected_dieu"])] + [(e["doc"], e["dieu"]) for e in q.get("also_expected", [])]
    return {(doc_key(d), str(i)) for d, i in pairs}


def _match(cited: set, keys: set) -> set:
    """Cited articles found in keys; a citation with no document matches any document with that Điều."""
    return {c for c in cited if c in keys or (c[0] is None and any(k[1] == c[1] for k in keys))}


def score_answer(q: dict, reply: str, rule_hits: list[dict]) -> dict:
    cited = cited_articles(reply)
    retrieved = {(doc_key(h.get("van_ban")), str(h.get("dieu"))) for h in rule_hits}
    out_of_scope = bool(q.get("out_of_scope"))
    rec = {"cited": sorted(map(list, cited), key=str), "retrieved": sorted(map(list, retrieved), key=str),
           "cite_recall": None, "cite_precision": None, "retr_recall": None,
           "grounded": len(_match(cited, retrieved)) / len(cited) if cited else None}
    if out_of_scope:
        rec["ok"] = not cited
        return rec
    expected = _expected(q)
    hit = {e for e in expected if e in cited or (None, e[1]) in cited}
    rec["cite_recall"] = len(hit) / len(expected)
    rec["cite_precision"] = len(_match(cited, expected)) / len(cited) if cited else None
    rec["retr_recall"] = len(expected & retrieved) / len(expected)
    rec["ok"] = hit == expected and rec["grounded"] == 1.0
    return rec


async def run_answer_eval(session, questions: list[dict], on_record=None) -> tuple[list[dict], str | None]:
    records = []
    for q in questions:
        rec = {"id": q["id"], "loai": q.get("loai") or ("d" if q.get("out_of_scope") else "a"), "intent": None,
               "rules_called": False, "n_rule_calls": 0, "queries": [], "outcome": None, "ms": None, "reply": None,
               "error_code": None, "sources": [], "n_sources": 0, "bad_sources": 0}
        try:
            r = await session.start(q["question"], user="eval_qa")
        except Exception as e:
            if is_quota_error(e):
                return records, "quota"
            rec.update(error_code=f"EXC:{type(e).__name__}", ok=False)
            records.append(rec)
            if on_record:
                on_record(rec)
            continue
        values = (await session.app.aget_state({"configurable": {"thread_id": r.thread_id}})).values
        cmd = values.get("command")
        queries = values.get("rule_queries") or []
        rec.update(intent=cmd.get("intent") if isinstance(cmd, dict) else getattr(cmd, "intent", None),
                   rules_called="search_rules" in (values.get("tools_used") or []), n_rule_calls=len(queries),
                   queries=queries, outcome=values.get("outcome"), ms=r.ms, reply=r.reply)
        hits = values.get("rule_hits") or []
        sources, ids = values.get("rule_sources") or [], {h.get("chunk_id") for h in hits}
        rec.update(sources=sources, n_sources=len({c for c in sources if c in ids}),
                   bad_sources=len([c for c in sources if c not in ids]))
        rec.update(score_answer(q, r.reply or "", hits))
        records.append(rec)
        if on_record:
            on_record(rec)
    return records, None


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def summarize_answers(records: list[dict]) -> dict:
    out = {}
    for loai in sorted({r["loai"] for r in records}):
        rs = [r for r in records if r["loai"] == loai]
        by_q: dict = {}
        for r in rs:
            by_q.setdefault(r["id"], []).append(bool(r.get("ok")))
        k = min((len(v) for v in by_q.values()), default=0)
        ms = sorted(r["ms"] for r in rs if r["ms"] is not None)
        out[loai] = {
            "n": len(rs),
            "routed_rules": _mean([float(r["intent"] == "hoi_quy_dinh") for r in rs]),
            "rules_called": _mean([float(r["rules_called"]) for r in rs]),
            "mean_rule_calls": _mean([r["n_rule_calls"] for r in rs if r["rules_called"]]),
            "retr_recall": _mean([r.get("retr_recall") for r in rs]),
            "cite_recall": _mean([r.get("cite_recall") for r in rs]),
            "cite_precision": _mean([r.get("cite_precision") for r in rs]),
            "grounded": _mean([r.get("grounded") for r in rs]),
            "with_sources": _mean([float(r.get("n_sources", 0) > 0) for r in rs if r["rules_called"]]),
            "bad_sources": sum(r.get("bad_sources", 0) for r in rs),
            "ok": _mean([float(bool(r.get("ok"))) for r in rs]),
            "k": k,
            "pass_all_k": _mean([float(all(v[:k])) for v in by_q.values()]),
            "pass_any_k": _mean([float(any(v[:k])) for v in by_q.values()]),
            "ms_mean": _mean(ms),
            "ms_p95": ms[min(len(ms) - 1, int(0.95 * len(ms)))] if ms else None,
        }
    return out
