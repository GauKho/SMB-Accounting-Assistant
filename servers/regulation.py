"""Regulation MCP server (stdio): `search_rules` over the ingested NĐ corpus.

Read-only on data/rag. Hybrid BM25 + FAISS retrieval, RRF fusion, cross-encoder rerank.
Run: python -m servers.regulation
"""

from __future__ import annotations

import os

os.environ.setdefault("SERVICE_NAME", "regulation-mcp")

import warnings
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from config import Settings
from core.amendments import doc_number
from core.errors import DomainError
from core.rag import normalize_text, rrf, tokenize_vi
from core.reg_graph import build_graph, references_index
from ingest import _as_embeddings, build_embeddings, model_slug
from logs import log_event, tool_log

N_CANDIDATES = 20
RANK_MODES = ("R1_bm25", "R2_dense", "R3_hybrid", "R3r_hybrid_rerank", "R4_graphrag")
# R4: the top GRAPH_SEEDS fused candidates each add up to GRAPH_PER_SEED chunks one reference away (either
# direction), at most GRAPH_PER_TARGET chunks per referenced Điều/Khoản; the reranker then scores them all.
GRAPH_SEEDS, GRAPH_PER_SEED, GRAPH_PER_TARGET = 10, 4, 2
# search_rules: each kept passage carries up to DAN_CHIEU_MAX passages it refers to ("quy định tại Điều 23"), so the
# answer can say what the referenced article requires instead of repeating a bare number.
DAN_CHIEU_MAX = 3

mcp = FastMCP("regulation")

# Loaded corpus / models, keyed so a new corpus_version or model name triggers a reload.
_cache: dict = {}


def build_reranker(model_name: str, device: str = ""):
    """Build the production cross-encoder. Separated for test monkeypatching."""
    try:
        from sentence_transformers import CrossEncoder
    except Exception as e:  # pragma: no cover - depends on env
        raise DomainError("MODEL_LOAD", "thiếu sentence-transformers để chạy reranker") from e
    try:
        return CrossEncoder(model_name, local_files_only=True, **({"device": device} if device else {}))
    except Exception as e:  # pragma: no cover - depends on env/model
        raise DomainError("MODEL_LOAD", f"không tải được reranker '{model_name}': {e}") from e


def _device_kw(device: str) -> dict:
    """Only pass device when set, so builders keep their one-argument form otherwise."""
    return {"device": device} if device else {}


def _embeddings(model_name: str, device: str = ""):
    if _cache.get("embed_model") != model_name:
        try:
            _cache["embeddings"] = _as_embeddings(build_embeddings(model_name, **_device_kw(device)))
        except Exception as e:
            raise DomainError("MODEL_LOAD", f"không tải được embedding '{model_name}': {e}") from e
        _cache["embed_model"] = model_name
    return _cache["embeddings"]


def _reranker(model_name: str, device: str = ""):
    if _cache.get("rerank_model") != model_name:
        _cache["reranker"] = build_reranker(model_name, **_device_kw(device))
        _cache["rerank_model"] = model_name
    return _cache["reranker"]


def _corpus(settings: Settings) -> dict:
    """FAISS store + BM25 over the same docs, reloaded when corpus_version changes."""
    store_dir = Path(settings.vector_store_dir) / model_slug(settings.embed_model)
    version_file = store_dir / "corpus_version"
    if not version_file.exists() or not (store_dir / "index.faiss").exists():
        raise DomainError("NO_INDEX", f"chưa có index tại {store_dir}; chạy python ingest.py trước")

    key = (str(store_dir), version_file.read_text(encoding="utf-8").strip())
    if _cache.get("corpus_key") == key:
        return _cache["corpus"]

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*langchain-community.*")
        from langchain_community.vectorstores import FAISS
    from rank_bm25 import BM25Okapi

    # Project-owned local file only (written by ingest.py).
    store = FAISS.load_local(
        str(store_dir),
        embeddings=_embeddings(settings.embed_model, settings.rag_device),
        allow_dangerous_deserialization=True,
    )
    docs = [store.docstore.search(doc_id) for doc_id in store.index_to_docstore_id.values()]
    if not docs:
        raise DomainError("NO_INDEX", f"index tại {store_dir} rỗng")
    corpus = {
        "store": store,
        "docs": docs,
        "bm25": BM25Okapi([tokenize_vi(d.page_content) for d in docs]),
        "links": _build_links(docs),
    }
    corpus["neighbors"], corpus["references"] = _graph_neighbors(docs)
    _cache["corpus"], _cache["corpus_key"] = corpus, key
    return corpus


def _graph_neighbors(docs: list) -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    """chunk_id -> indices of chunks one DAN_CHIEU edge away: (both ways, the text it refers to first; the text it
    refers to only)."""
    by_key: dict[str, list[int]] = {}
    for i, d in enumerate(docs):
        m = d.metadata
        by_key.setdefault(f"{m['source']}:{m['dieu']}", []).append(i)
        by_key.setdefault(f"{m['source']}:{m['dieu']}:{m['khoan']}", []).append(i)
    index = {d.metadata["chunk_id"]: i for i, d in enumerate(docs)}
    forward: dict[str, list[int]] = {}
    backward: dict[str, list[int]] = {}
    for src, targets in references_index(build_graph(docs)).items():
        for t in targets:
            # a khoản the chunker did not number (Luật 48 Điều 9 is all "khoản 0"): take its Điều instead
            for j in (by_key.get(t) or by_key.get(":".join(t.split(":")[:2]), []))[:GRAPH_PER_TARGET]:
                forward.setdefault(src, []).append(j)
                backward.setdefault(docs[j].metadata["chunk_id"], []).append(index[src])
    both = {cid: list(dict.fromkeys(forward.get(cid, []) + backward.get(cid, []))) for cid in {*forward, *backward}}
    return both, {cid: list(dict.fromkeys(js)) for cid, js in forward.items()}


def _build_links(docs: list) -> dict:
    """Reverse index from amended provisions to the amending khoản.

    Keys are (doc_number, dieu, khoan | None); None means the whole Điều.
    amend values: one entry per amending khoản, children grouped in docstore order.
    """
    groups: dict[tuple, dict] = {}
    for doc in docs:
        meta = doc.metadata
        if not meta.get("sua_doi"):
            continue
        group = groups.setdefault(
            (meta["source"], meta["dieu"], meta["khoan"]),
            {"meta": meta, "chunk_ids": [], "texts": []},
        )
        group["chunk_ids"].append(meta["chunk_id"])
        group["texts"].append(doc.page_content)

    amend: dict[tuple, list[dict]] = {}
    repeal: dict[tuple, list[str]] = {}
    for group in groups.values():
        meta = group["meta"]
        by_key: dict[tuple, dict] = {}
        for t in meta["sua_doi"]:
            key = (meta["sua_doi_van_ban"], t["dieu"], t["khoan"])
            if t["loai"] == "bai_bo":
                where = f"bị bãi bỏ bởi {meta['van_ban']}, Điều {meta['dieu']}, Khoản {meta['khoan']}"
                note = f"điểm {t['diem']} {where}" if t["diem"] else where
                if note not in repeal.setdefault(key, []):
                    repeal[key].append(note)
                continue
            entry = by_key.get(key)
            if entry is None:
                entry = by_key[key] = {
                    "van_ban": meta["van_ban"],
                    "dieu": meta["dieu"],
                    "khoan": meta["khoan"],
                    "chunk_ids": group["chunk_ids"],
                    "text": "\n".join(group["texts"]),
                    "diem": [],
                }
                amend.setdefault(key, []).append(entry)
            if t["diem"] and t["diem"] not in entry["diem"]:
                entry["diem"].append(t["diem"])
    return {"amend": amend, "repeal": repeal}


def _annotate(hit: dict, corpus: dict, settings: Settings) -> dict:
    """Add sua_doi / sua_doi_boi / bai_bo to a result; ranking fields untouched."""
    doc = doc_number(hit["van_ban"])
    keys = []
    if doc:
        if hit["khoan"] != "0":
            keys.append((doc, hit["dieu"], hit["khoan"]))
        keys.append((doc, hit["dieu"], None))

    links = corpus["links"]
    sua_doi_boi, bai_bo = [], []
    for key in keys:
        for e in links["amend"].get(key, []):
            if key[2] is None:
                pham_vi = "cả Điều"
            else:
                pham_vi = f"khoản {key[2]}" + (f" (điểm {', '.join(e['diem'])})" if e["diem"] else "")
            sua_doi_boi.append({
                "van_ban": e["van_ban"],
                "dieu": e["dieu"],
                "khoan": e["khoan"],
                "chunk_ids": list(e["chunk_ids"]),
                "pham_vi": pham_vi,
                "text": e["text"][: settings.rag_max_chunk_chars],
            })
        bai_bo.extend(links["repeal"].get(key, []))
    hit["sua_doi"] = hit.get("sua_doi") or []
    hit["sua_doi_boi"] = sua_doi_boi
    hit["bai_bo"] = "; ".join(bai_bo) or None
    return hit


def _hit(doc) -> dict:
    meta = doc.metadata
    return {
        "source": meta.get("source"),
        "van_ban": meta.get("van_ban"),
        "dieu": meta.get("dieu"),
        "khoan": meta.get("khoan"),
        "chunk_id": meta.get("chunk_id"),
        "text": doc.page_content,
        "sua_doi": meta.get("sua_doi") or [],
    }


def rank(query: str, mode: str, n: int = N_CANDIDATES) -> list[dict]:
    """Ranked candidates, best first, for one retrieval mode (E1 in the proposal; R3r is what the tool uses)."""
    if mode not in RANK_MODES:
        raise DomainError("BAD_REQUEST", f"mode phải là một trong {RANK_MODES}")
    query = normalize_text(query or "").strip()
    settings = Settings()
    corpus = _corpus(settings)
    docs = corpus["docs"]

    scores = corpus["bm25"].get_scores(tokenize_vi(query))
    bm25_order = sorted((i for i in range(len(docs)) if scores[i] > 0), key=lambda i: -scores[i])
    bm25_hits = [{**_hit(docs[i]), "bm25_rank": r} for r, i in enumerate(bm25_order[:n], start=1)]
    if mode == "R1_bm25":
        return bm25_hits
    dense_docs = corpus["store"].similarity_search(query, k=min(n, len(docs)))
    dense_hits = [{**_hit(d), "dense_rank": r} for r, d in enumerate(dense_docs, start=1)]
    if mode == "R2_dense":
        return dense_hits

    candidates = rrf(bm25_hits, dense_hits)
    if mode == "R3_hybrid":
        return candidates[:n]
    if mode == "R4_graphrag":
        seen = {c["chunk_id"] for c in candidates}
        for seed in candidates[:GRAPH_SEEDS]:
            for j in corpus["neighbors"].get(seed["chunk_id"], [])[:GRAPH_PER_SEED]:
                hit = _hit(docs[j])
                if hit["chunk_id"] not in seen:
                    seen.add(hit["chunk_id"])
                    candidates.append({**hit, "graph_from": seed["chunk_id"]})
    rerank = _reranker(settings.rerank_model, settings.rag_device).predict([(query, c["text"]) for c in candidates])
    for cand, score in zip(candidates, rerank):
        cand["rerank"] = float(score)
    return sorted(candidates, key=lambda c: -c["rerank"])


def _search(query: str, top_k: int) -> list[dict]:
    query = normalize_text(query or "").strip()
    if not query:
        raise DomainError("BAD_REQUEST", "query rỗng")
    if not 1 <= top_k <= N_CANDIDATES:
        raise DomainError("BAD_REQUEST", f"top_k phải trong khoảng 1..{N_CANDIDATES}")

    settings = Settings()
    corpus = _corpus(settings)
    top = rank(query, "R3r_hybrid_rerank")[:top_k]

    for cand in top:
        cand["kept"] = cand["rerank"] >= settings.rag_min_score
        _annotate(cand, corpus, settings)
    log_event(
        "rag_top5",
        query=query,
        min_score=settings.rag_min_score,
        items=[
            {
                "chunk_id": c["chunk_id"],
                "rerank": round(c["rerank"], 4),
                "kept": c["kept"],
                "bm25_rank": c.get("bm25_rank"),
                "dense_rank": c.get("dense_rank"),
                "amended": bool(c["sua_doi_boi"] or c["bai_bo"]),
            }
            for c in top
        ],
    )

    kept = [
        {
            **{k: c[k] for k in ("source", "van_ban", "dieu", "khoan", "chunk_id", "text")},
            "score": c["rerank"],
            **{k: c[k] for k in ("sua_doi", "sua_doi_boi", "bai_bo")},
        }
        for c in top
        if c["kept"]
    ]
    if not kept:
        raise DomainError("NO_RESULT", "không có điều khoản đủ liên quan")
    shown = {h["chunk_id"] for h in kept}
    for h in kept:
        h["dan_chieu"] = []
        for j in corpus["references"].get(h["chunk_id"], []):
            ref = _hit(corpus["docs"][j])
            if ref["chunk_id"] in shown or len(h["dan_chieu"]) == DAN_CHIEU_MAX:
                continue
            shown.add(ref["chunk_id"])
            h["dan_chieu"].append({k: ref[k] for k in ("van_ban", "dieu", "khoan", "chunk_id")}
                                  | {"text": ref["text"][: settings.rag_max_chunk_chars]})
    return kept


@mcp.tool()
def search_rules(query: str, top_k: int = 5) -> list[dict]:
    """Tìm điều khoản liên quan đến câu hỏi trong các văn bản còn hiệu lực: hóa đơn, chứng từ (NĐ 254/2026/NĐ-CP,
    TT 91/2026/TT-BTC), quản lý thuế, thuế GTGT, giao dịch điện tử, phí và lệ phí, tài sản công,
    phòng chống rửa tiền, quản lý rủi ro thuế (các luật, nghị định, thông tư được NĐ 254 dẫn chiếu).

    Trả về tối đa top_k đoạn (source, van_ban, dieu, khoan, chunk_id, text, score) đã rerank
    và vượt ngưỡng liên quan; lỗi NO_RESULT nếu không có đoạn nào đủ liên quan.
    Mỗi đoạn kèm dan_chieu: các đoạn mà đoạn này dẫn chiếu tới ("quy định tại Điều 23"), có chunk_id và text.
    Mỗi đoạn kèm sua_doi (đoạn này sửa điều khoản nào), sua_doi_boi (đoạn văn bản khác đã sửa
    đoạn này, kèm text bản sửa) và bai_bo (chuỗi nếu đoạn đã bị bãi bỏ, None nếu không):
    khi sua_doi_boi hoặc bai_bo có giá trị, trả lời theo nội dung bản sửa, không theo text gốc.
    """
    with tool_log("search_rules", query=query, top_k=top_k):
        return _search(query, top_k)


def _warm_up() -> None:
    """Load native libs and models before mcp.run() starts reading stdin.

    On Windows, loading a DLL (numpy/faiss/torch/CUDA) while the stdio reader thread has a
    pending read on the stdin pipe deadlocks; the first search_rules call hung forever.
    """
    import faiss  # noqa: F401
    import numpy  # noqa: F401
    import rank_bm25  # noqa: F401

    settings = Settings()
    try:
        _reranker(settings.rerank_model, settings.rag_device).predict([("hóa đơn", "hóa đơn điện tử")])
    except DomainError as e:
        log_event("warmup_error", code=e.code, error=str(e))
    try:
        _corpus(settings)["store"].similarity_search("hóa đơn", k=1)
    except DomainError as e:
        log_event("warmup_error", code=e.code, error=str(e))


if __name__ == "__main__":
    _warm_up()
    mcp.run()
