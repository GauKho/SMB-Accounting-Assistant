"""Offline retrieval eval (E1 subset): hit@k and MRR per question type, refusal, R3r threshold sweep."""

from __future__ import annotations

from servers.regulation import RANK_MODES, rank

THRESHOLDS = (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
MIN_SCORE = 0.7  # RAG_MIN_SCORE in config.py; the sweep checks it
SCORED_MODE = "R3r_hybrid_rerank"


def _first(ranked: list[dict], doc: str, dieu: str) -> int | None:
    return next((i for i, c in enumerate(ranked, start=1) if (c.get("van_ban"), c.get("dieu")) == (doc, dieu)), None)


def run_rag(questions: list[dict], modes: list[str], k: int = 5) -> list[dict]:
    records = []
    for mode in modes:
        for q in questions:
            ranked = rank(q["question"], mode)
            rec = {"id": q["id"], "loai": q.get("loai") or ("d" if q.get("out_of_scope") else "a"), "mode": mode,
                   "rank": None, "all_found_at": None, "hit_rerank": None,
                   "top_rerank": (ranked[0]["rerank"] if ranked else 0.0) if mode == SCORED_MODE else None,
                   "top": [(c.get("van_ban"), c.get("dieu")) for c in ranked[:k]]}
            if q.get("expected_doc"):
                rec["rank"] = _first(ranked, q["expected_doc"], q["expected_dieu"])
                if rec["rank"] and mode == SCORED_MODE:
                    rec["hit_rerank"] = ranked[rec["rank"] - 1]["rerank"]
                pairs = [(q["expected_doc"], q["expected_dieu"])] + [(e["doc"], e["dieu"]) for e in q.get("also_expected", [])]
                found = [_first(ranked, d, i) for d, i in pairs]
                rec["all_found_at"] = None if None in found else max(found)
            records.append(rec)
    return records


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def summarize_rag(records: list[dict], thresholds: tuple[float, ...] = THRESHOLDS) -> dict:
    out: dict = {}
    for mode in dict.fromkeys(r["mode"] for r in records):
        rs = [r for r in records if r["mode"] == mode]
        by_type: dict = {}
        for loai in sorted({r["loai"] for r in rs}):
            group = [r for r in rs if r["loai"] == loai]
            m: dict = {"n": len(group)}
            if loai == "d":
                m["refusal"] = (_mean([float(r["top_rerank"] < MIN_SCORE) for r in group])
                                if mode == SCORED_MODE else None)
            else:
                for k in (1, 3, 5):
                    m[f"hit@{k}"] = _mean([float(r["rank"] is not None and r["rank"] <= k) for r in group])
                m["mrr"] = _mean([1 / r["rank"] if r["rank"] else 0.0 for r in group])
                if loai == "b":
                    m["all@5"] = _mean([float(r["all_found_at"] is not None and r["all_found_at"] <= 5) for r in group])
            by_type[loai] = m
        if mode == SCORED_MODE:
            inside = [r for r in rs if r["loai"] != "d"]
            outside = [r for r in rs if r["loai"] == "d"]
            by_type["sweep"] = [
                {"threshold": t,
                 "in_scope_ok": _mean([float(r["rank"] is not None and r["rank"] <= 5 and r["hit_rerank"] >= t)
                                       for r in inside]),
                 "out_scope_refused": _mean([float(r["top_rerank"] < t) for r in outside])}
                for t in thresholds]
        out[mode] = by_type
    return out


__all__ = ["RANK_MODES", "THRESHOLDS", "run_rag", "summarize_rag"]
