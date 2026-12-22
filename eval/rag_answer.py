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
- alternatives: an article another passage of which answers the same part ("for" an expected one, with a reason);
  citing it counts as citing that expected article. Each cited article stands for at most one expected article.
- with_sources: share of runs that called search_rules where the model named at least one retrieved passage as
  a source (qa_agent then writes the "Căn cứ: ..." line); bad_sources: sources it named that were not retrieved.
"""

from __future__ import annotations

import itertools
import re
import unicodedata

from agent.session import is_quota_error

# shortcut: a document is keyed by its leading number ("254", "91"); Luật 15/2017/QH14 and TT 15/2022/TT-BTC share
# "15", harmless while no label names either; key by number/year when a label does.
# A law named without its number ("Điều 13 Luật Thuế GTGT") is keyed by its name in _LAWS; a name not there is
# keyed "Luật", so its articles are not taken for those of a decree named earlier.
_DOC = re.compile(r"(?:Nghị\s+định|NĐ|Thông\s+tư|TT)(?:-[A-ZĐ]+)?\s+(?:số\s+)?(\d+)(?:/\d{4})?|(\d+)/\d{4}/(?:NĐ|TT|QH)"
                  r"|(?-i:Luật)(?:\s+(?:(?!Luật)[^\d,.;:()]){1,60}?\s+(?:số\s+)?(\d+)/\d{4}|(?=\s+(?-i:[A-ZĐ])))", re.IGNORECASE)
# shortcut: the laws of data/regulations by name (lower case, with the short forms replies use); add a line when a
# law joins the corpus, or read the names from the index when that happens often.
_LAWS = {"quản lý thuế": "108", "phòng, chống rửa tiền": "14", "phòng chống rửa tiền": "14",
         "quản lý, sử dụng tài sản công": "15", "quản lý sử dụng tài sản công": "15", "giao dịch điện tử": "20",
         "thuế giá trị gia tăng": "48", "giá trị gia tăng": "48", "thuế gtgt": "48", "gtgt": "48",
         "phí và lệ phí": "97"}
# "... thay thế (và bãi bỏ) Thông tư số 31/2021" names the document replaced: an Điều nearby is not one of its own
_ENDS = r"(?:thay\s+thế|bãi\s+bỏ|(?:làm\s+)?hết\s+hiệu\s+lực(?:\s+thi\s+hành)?)"
_REPLACED_BEFORE = re.compile(rf"{_ENDS}(?:\s*(?:và|,)\s*{_ENDS})*\s+$", re.IGNORECASE)
# "Thông tư 32/2025/TT-BTC (và các Nghị định trên) đã hết hiệu lực": a document named before its end, no other in between
_REPLACED_AFTER = re.compile(r"(?:\s+và\s+các\s+(?:Nghị\s+định|Thông\s+tư|văn\s+bản)\s+(?:nêu\s+)?(?:trên|này))?"
                             r"(?:(?!Nghị\s+định|Thông\s+tư|Luật|văn\s+bản)[^.;:\n]){0,40}?\s"
                             r"(?:(?:đã|bị|cũng|sẽ)\s+)*(?:hết\s+hiệu\s+lực|bị\s+thay\s+thế|bị\s+bãi\s+bỏ)", re.IGNORECASE)
# a list under "... các Nghị định sau đây hết hiệu lực thi hành:" names replaced documents, not the answer's basis
_LIST_ITEM = re.compile(r"(\s*)(?:[-+*•]|[a-zđ]\)|\d+[.)])\s")
# "Điều 23 Khoản 15, điểm a Nghị định 181": the document after the Khoản/điểm is as close as one right after Điều
_CLAUSE_AFTER = re.compile(r"(?:\s*,?\s*(?:khoản|điểm)\s+\d*[a-zđ]?\b)+", re.IGNORECASE)
_NUMBER_TAIL = re.compile(r"(?:/[\w\-]+)+")  # "/NĐ-CP", "/2024/QH15": part of the document's name, for distances
_APPENDIX = re.compile(r"Phụ\s+lục(?:\s+([IVX]+)\b)?", re.IGNORECASE)
# "Mẫu số 04/SS-HĐĐT Phụ lục III", "01/TB-RSĐT Phụ lục IV" name a form, not a legal basis; "91/2026/TT-BTC" is no form
_FORM_BEFORE = re.compile(r"(?:Mẫu\s+(?:số\s+)?\S+|\b\d{2}/[A-ZĐ]\S*)\s*$", re.IGNORECASE)
_DIEU = re.compile(r"Điều\s+(\d+[a-z]?)((?:\s*(?:,|và|hoặc)\s*(?:Điều\s+)?\d+[a-z]?\b)*)", re.IGNORECASE)
_SEGMENT = re.compile(r"\n|(?<=[.;:!?])\s+(?=[A-ZĐ\-•])")


def doc_key(text: str | None) -> str | None:
    m = _DOC.search(unicodedata.normalize("NFC", text or ""))
    return _key(m) if m else None


def _key(m: re.Match) -> str:
    if m.group(1) or m.group(2) or m.group(3):
        return m.group(1) or m.group(2) or m.group(3)
    after = " ".join(m.string[m.end():m.end() + 60].split()).lower()
    names = [n for n in _LAWS if after.startswith(n) and not after[len(n):len(n) + 1].isalnum()]
    return _LAWS[max(names, key=len)] if names else "Luật"


def cited_articles(reply: str) -> set[tuple[str | None, str]]:
    """(document number, Điều) cited in a reply. An Điều takes the nearest document named in the same sentence,
    before ("Nghị định 254 (Điều 3)") or after ("Điều 3 Nghị định 254"), the one after on a tie; else the last
    document named earlier in the reply; None if none. A document named as replaced ("thay thế Thông tư 31",
    "Thông tư 32 đã hết hiệu lực") is passed over, and so is a list under "... sau đây hết hiệu lực thi hành:"."""
    text = unicodedata.normalize("NFC", reply or "")
    out: set = set()
    last_doc, replaced_list = None, None  # replaced_list: depth of the header of a list of replaced documents
    for seg in _SEGMENT.split(text):
        item = _LIST_ITEM.match(seg)
        depth = len(item.group(1)) + 0.5 if item else len(seg) - len(seg.lstrip())
        if replaced_list is not None:
            if item and depth > replaced_list:
                continue
            replaced_list = None
        if re.search(_ENDS, seg, re.IGNORECASE) and seg.rstrip().endswith(":"):
            replaced_list = depth
        docs = [(m.start(), end, _key(m)) for m in _DOC.finditer(seg)
                for end in [(_NUMBER_TAIL.match(seg, m.end()) or m).end()]
                if not _REPLACED_BEFORE.search(seg[:m.start()]) and not _REPLACED_AFTER.match(seg, end)]
        refs = [(m, [m.group(1)] + re.findall(r"\d+[a-z]?", m.group(2) or "")) for m in _DIEU.finditer(seg)]
        refs += [(m, ["Phụ lục" + (f" {m.group(1).upper()}" if m.group(1) else "")]) for m in _APPENDIX.finditer(seg)
                 if not _FORM_BEFORE.search(seg[:m.start()])]
        for m, nums in refs:
            tail = _CLAUSE_AFTER.match(seg, m.end())
            stop = tail.end() if tail else m.end()
            near = [(start - stop if start >= stop else m.start() - end + 0.5, d) for start, end, d in docs]
            doc = min(near)[1] if near else last_doc
            for n in nums:
                out.add((doc, n))
        if docs:
            last_doc = docs[-1][2]
    return out


def _expected(q: dict) -> set[tuple[str, str]]:
    pairs = [(q["expected_doc"], q["expected_dieu"])] + [(e["doc"], e["dieu"]) for e in q.get("also_expected", [])]
    return {(doc_key(d), str(i)) for d, i in pairs}


def _options(q: dict) -> dict[tuple, set[tuple]]:
    """Each expected article -> the articles accepted for its part: itself plus its alternatives."""
    opts = {e: {e} for e in _expected(q)}
    for a in q.get("alternatives", []):
        opts[(doc_key(a["for_doc"]), str(a["for_dieu"]))].add((doc_key(a["doc"]), str(a["dieu"])))
    return opts


def _cover(opts: dict, have: set) -> set:
    """Largest set of expected articles each matched to a distinct article in have (or a doc-less citation)."""
    def ok(k, c):
        return c in have or (None, c[1]) in have
    best: set = set()
    keys = list(opts)
    for picks in itertools.product(*[[None, *sorted(opts[k], key=str)] for k in keys]):
        used = [c for c in picks if c is not None]
        if len(set(used)) == len(used) and all(c is None or ok(k, c) for k, c in zip(keys, picks)):
            got = {k for k, c in zip(keys, picks) if c is not None}
            best = got if len(got) > len(best) else best
    return best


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
    opts = _options(q)
    expected, accepted = set(opts), set().union(*opts.values())
    hit = _cover(opts, cited)
    rec["cite_recall"] = len(hit) / len(expected)
    rec["cite_precision"] = len(_match(cited, accepted)) / len(cited) if cited else None
    rec["retr_recall"] = len(_cover(opts, retrieved)) / len(expected)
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
            rec.update(error_code=f"EXC:{type(e).__name__}", error=str(e)[:300], ok=False)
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
        # a run that raised (an API error, a malformed model reply) says nothing about the answer: count it apart
        failed = [r for r in records if r["loai"] == loai and str(r.get("error_code") or "").startswith("EXC:")]
        rs = [r for r in records if r["loai"] == loai and r not in failed]
        by_q: dict = {}
        for r in rs:
            by_q.setdefault(r["id"], []).append(bool(r.get("ok")))
        k = min((len(v) for v in by_q.values()), default=0)
        ms = sorted(r["ms"] for r in rs if r["ms"] is not None)
        out[loai] = {
            "n": len(rs),
            "errors": len(failed),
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
            # LLM judge (eval.judge), None until a run is judged; judged records only
            "judge_correct": _mean([float(r["judge_verdict"] == "correct") for r in rs if r.get("judge_verdict")]),
            "judge_wrong": _mean([float(r["judge_verdict"] == "wrong") for r in rs if r.get("judge_verdict")]),
            "ms_mean": _mean(ms),
            "ms_p95": ms[min(len(ms) - 1, int(0.95 * len(ms)))] if ms else None,
        }
    return out


def rescore(records: list[dict], questions: list[dict]) -> list[dict]:
    """Score saved answers again with the current questions file (labels, alternatives) and scorer."""
    by_id = {q["id"]: q for q in questions}
    out = []
    for r in records:
        r = dict(r)
        if r.get("reply") is not None and r["id"] in by_id:
            hits = [{"van_ban": f"{d}/2026/NĐ" if d else None, "dieu": i} for d, i in r.get("retrieved") or []]
            r.update(score_answer(by_id[r["id"]], r["reply"], hits))
        out.append(r)
    return out
