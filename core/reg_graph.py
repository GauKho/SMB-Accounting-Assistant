"""Regulation graph (proposal 12.2): nodes and edges parsed from the indexed chunks. Pure, no LLM.

nodes: id -> {id, loai, van_ban, source, hieu_luc_tu, hieu_luc_den}
  van_ban node id = source ("254_2026_ND-CP_713085"); dieu node id = "source:dieu"; khoan node id = chunk_id.
  A replaced document that is not indexed is still a van_ban node (id = its number), with hieu_luc_den.
edges: (src, dst, loai, ngay_hieu_luc)
  THUOC     khoan -> dieu -> van_ban
  DAN_CHIEU khoan -> "source:dieu" or "source:dieu:khoan" (a reference in the text; may cover several chunks)
  THAY_THE  van_ban -> replaced document number, dated with the replacing document's hieu_luc_tu

shortcut: built in memory from the docstore at corpus load, not saved to SQLite; persist it when edges need
a manual review step (proposal 12.2) or the corpus outgrows a rebuild per load.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from core.amendments import doc_number

_ITEM = r"(?:điểm\s+[a-zđ](?:\.\d+)*|[a-zđ]\.\d+(?:\.\d+)*|khoản\s+\d+|Điều\s+\d+[a-z]?)"
# a list such as "khoản 7, khoản 8 Điều 10, điểm a.2, a.3 khoản 2 Điều 12": one run, one target document after it
_RUN = re.compile(rf"{_ITEM}(?:\s*(?:,|và|hoặc)?\s*{_ITEM})*", re.IGNORECASE)
_RUN_PART = re.compile(r"(khoản|Điều)\s+(\d+[a-z]?)", re.IGNORECASE)
# what the chain refers to: another document by number, "... này" (same document), or nothing (same document)
_TARGET = re.compile(
    r"\s+(?:của\s+)?(?:(?P<other>Nghị định|Thông tư|Luật|Nghị quyết|Quyết định)(?:\s+số\s+(?P<num>\d+/\d{4}/[A-ZĐ]+(?:-[A-ZĐ]+)*))?"
    r"(?P<this>\s+này)?)?",
    re.IGNORECASE)
_SAME_DIEU = re.compile(r"khoản\s+(\d+)\s+Điều\s+này", re.IGNORECASE)
_EFFECTIVE = re.compile(r"có\s+hiệu\s+lực\s+thi\s+hành\s+(?:kể\s+)?từ\s+ngày\s+(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+(\d{4})",
                        re.IGNORECASE)
_EXPIRES = re.compile(r"hết\s+hiệu\s+lực", re.IGNORECASE)
_ITEM_DOC = re.compile(r"(?:^|[a-zđ]\)\s+|,\s+)(?:Điều\s+\d+\s+)?(?:Nghị định|Thông tư)\s+số\s+(\d+/\d{4}/[A-ZĐ]+(?:-[A-ZĐ]+)*)")


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _body(text: str) -> str:
    """Chunk text without the "<van_ban>, Điều n (...), Khoản k: " prefix, which would read as a self-reference."""
    head, sep, rest = text.partition(": ")
    return rest if sep and head.count("Điều") <= 1 and len(head) < 400 else text


def law_names(van_bans) -> dict[str, str]:
    """Law name -> number, from index titles: "Luật Thuế giá trị gia tăng số 48/2024/QH15" gives
    {"thuế giá trị gia tăng": "48/2024/QH"} (doc_number's form). A text often names a law without its number."""
    out = {}
    for v in van_bans:
        m = re.match(r"Luật\s+(.+?)\s+số\s+\d+/\d{4}/", _nfc(v or ""))
        if m:
            out[" ".join(m.group(1).lower().split())] = doc_number(v)  # the same form as the graph's by_number keys
    return out


def _law_by_name(text: str, start: int, laws: dict[str, str]) -> str | None:
    """The number of the law whose name starts text[start:] ("Luật| Thuế giá trị gia tăng ..."), longest name first."""
    after = " ".join(text[start:start + 120].split()).lower()
    names = [n for n in laws if after.startswith(n) and not after[len(n):len(n) + 1].isalnum()]
    return laws[max(names, key=len)] if names else None


def parse_references(text: str, laws: dict[str, str] | None = None) -> list[dict]:
    """[{dieu, khoan, doc}] in reading order; doc = a document number, or None for the same document.

    In a run, the khoản listed before an Điều belong to it; the document named after the run applies to all.
    laws (from law_names) resolves a law named without its number ("Điều 9 của Luật Thuế giá trị gia tăng").
    """
    text = _nfc(text)
    out: list[dict] = []
    for run in _RUN.finditer(text):
        refs, pending = [], []
        for kind, num in _RUN_PART.findall(run.group(0)):
            if kind.lower() == "khoản":
                pending.append(num)
            else:
                refs += [(num, k) for k in pending] or [(num, None)]
                pending = []
        if not refs:
            continue
        target = _TARGET.match(text, run.end())
        if target and target.group("other") and not target.group("this"):
            doc = target.group("num")
            if not doc and target.group("other").lower() == "luật" and laws:
                doc = _law_by_name(text, target.end(), laws)
            if not doc:  # a law outside the index, a bare "Nghị định": not resolvable
                continue
        else:
            doc = None
        out += [{"dieu": d, "khoan": k, "doc": doc} for d, k in refs]
    return out


def _effective(text: str) -> str | None:
    m = _EFFECTIVE.search(_nfc(text))
    return date(int(m[3]), int(m[2]), int(m[1])).isoformat() if m else None


def replaced_documents(text: str) -> list[str]:
    """Numbers of the documents a "... hết hiệu lực" clause ends; only the head document of each list item,
    so a document named inside another's title ("sửa đổi ... của Nghị định số 123") is not taken."""
    text = _nfc(text)
    if not _EXPIRES.search(text):
        return []
    found = []
    for m in _ITEM_DOC.finditer(text.split(":", 1)[-1] if re.search(r"sau\s+đây", text) else text):
        if m.group(1) not in found:
            found.append(m.group(1))
    return found


def build_graph(docs: list) -> dict:
    """docs: LangChain Documents of the index (metadata source, van_ban, dieu, khoan, chunk_id)."""
    nodes: dict[str, dict] = {}
    edges: list[tuple[str, str, str, str | None]] = []
    by_number = {doc_number(d.metadata.get("van_ban")): d.metadata["source"] for d in docs}
    laws = law_names({d.metadata.get("van_ban") for d in docs})
    effective: dict[str, str] = {}
    for d in docs:
        m = d.metadata
        src, dieu = m["source"], m["dieu"]
        if src not in nodes:
            nodes[src] = {"id": src, "loai": "van_ban", "van_ban": m.get("van_ban"), "source": src,
                          "hieu_luc_tu": None, "hieu_luc_den": None}
        dieu_id = f"{src}:{dieu}"
        if dieu_id not in nodes:
            nodes[dieu_id] = {"id": dieu_id, "loai": "dieu", "van_ban": m.get("van_ban"), "source": src}
            edges.append((dieu_id, src, "THUOC", None))
        nodes[m["chunk_id"]] = {"id": m["chunk_id"], "loai": "khoan", "van_ban": m.get("van_ban"), "source": src,
                                "dieu": dieu, "khoan": m.get("khoan")}
        edges.append((m["chunk_id"], dieu_id, "THUOC", None))
        body = _body(d.page_content)
        in_effect_article = (m.get("ten_dieu") or "").lower().startswith("hiệu lực")
        if in_effect_article and (day := _effective(body)) and src not in effective:
            effective[src] = day
        for ref in parse_references(body, laws):
            target_src = by_number.get(ref["doc"]) if ref["doc"] else src
            if target_src is None:
                continue  # a document outside the index
            if target_src == src and ref["dieu"] == dieu and not ref["khoan"]:
                continue  # "Điều này" style self-reference
            dst = f"{target_src}:{ref['dieu']}" + (f":{ref['khoan']}" if ref["khoan"] else "")
            edges.append((m["chunk_id"], dst, "DAN_CHIEU", None))
        for k in _SAME_DIEU.findall(body):
            if k != m.get("khoan"):
                edges.append((m["chunk_id"], f"{dieu_id}:{k}", "DAN_CHIEU", None))
        for num in replaced_documents(body):
            if num != doc_number(m.get("van_ban")):
                edges.append((src, num, "THAY_THE", None))
    for src, day in effective.items():
        nodes[src]["hieu_luc_tu"] = day
    dated = []
    for s, t, loai, _ in edges:
        if loai == "THAY_THE":
            day = effective.get(s)
            old = nodes.setdefault(t, {"id": t, "loai": "van_ban", "van_ban": t, "source": None,
                                       "hieu_luc_tu": None, "hieu_luc_den": None})
            old["hieu_luc_den"] = min(filter(None, [old["hieu_luc_den"], day]), default=None)
            dated.append((s, t, loai, day))
        else:
            dated.append((s, t, loai, None))
    return {"nodes": nodes, "edges": list(dict.fromkeys(dated))}


def references_index(graph: dict) -> dict[str, list[str]]:
    """chunk_id -> DAN_CHIEU targets ("source:dieu" or "source:dieu:khoan"), in edge order."""
    out: dict[str, list[str]] = {}
    for s, t, loai, _ in graph["edges"]:
        if loai == "DAN_CHIEU":
            out.setdefault(s, []).append(t)
    return out
