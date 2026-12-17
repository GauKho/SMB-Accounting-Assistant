"""Offline retrieval eval: hit@k, MRR per question type, refusal, threshold sweep."""

from __future__ import annotations

import pytest

import eval.rag as rag

ND = "Nghị định 254/2026/NĐ-CP"
TT = "Thông tư 91/2026/TT-BTC"


def _chunk(doc, dieu, score=None):
    c = {"chunk_id": f"{doc}:{dieu}", "van_ban": doc, "dieu": dieu, "khoan": "1", "text": "..."}
    if score is not None:
        c["rerank"] = score
    return c


@pytest.fixture
def stub(monkeypatch):
    table: dict = {}
    monkeypatch.setattr(rag, "rank", lambda query, mode, n=20: table[(query, mode)])
    return table


def test_hit_and_mrr(stub):
    stub[("q", "R1_bm25")] = [_chunk(ND, "3"), _chunk(ND, "9"), _chunk(TT, "4")]
    qs = [{"id": "x", "question": "q", "loai": "a", "expected_doc": ND, "expected_dieu": "9"}]
    m = rag.summarize_rag(rag.run_rag(qs, ["R1_bm25"]))["R1_bm25"]["a"]
    assert (m["hit@1"], m["hit@3"], m["hit@5"], m["mrr"]) == (0.0, 1.0, 1.0, 0.5)


def test_phu_luc_dieu_matches_string(stub):
    stub[("q", "R2_dense")] = [_chunk(TT, "Phụ lục I")]
    qs = [{"id": "x", "question": "q", "loai": "a", "expected_doc": TT, "expected_dieu": "Phụ lục I"}]
    assert rag.run_rag(qs, ["R2_dense"])[0]["rank"] == 1


def test_refusal_none_for_modes_without_scores(stub):
    stub[("ngoài", "R1_bm25")] = [_chunk(ND, "3")]
    stub[("ngoài", "R3r_hybrid_rerank")] = [_chunk(ND, "3", 0.2)]
    qs = [{"id": "d1", "question": "ngoài", "loai": "d", "out_of_scope": True}]
    s = rag.summarize_rag(rag.run_rag(qs, ["R1_bm25", "R3r_hybrid_rerank"]))
    assert s["R1_bm25"]["d"]["refusal"] is None
    assert s["R3r_hybrid_rerank"]["d"]["refusal"] == 1.0


def test_sweep_counts(stub):
    mode = "R3r_hybrid_rerank"
    stub[("a1", mode)] = [_chunk(ND, "9", 0.65)]
    stub[("a2", mode)] = [_chunk(ND, "10", 0.85)]
    stub[("d1", mode)] = [_chunk(ND, "3", 0.4)]
    qs = [{"id": "1", "question": "a1", "loai": "a", "expected_doc": ND, "expected_dieu": "9"},
          {"id": "2", "question": "a2", "loai": "a", "expected_doc": ND, "expected_dieu": "10"},
          {"id": "3", "question": "d1", "loai": "d", "out_of_scope": True}]
    sweep = rag.summarize_rag(rag.run_rag(qs, [mode]))[mode]["sweep"]
    at = {round(row["threshold"], 1): row for row in sweep}
    assert at[0.7]["in_scope_ok"] == 0.5 and at[0.7]["out_scope_refused"] == 1.0
    assert at[0.3]["in_scope_ok"] == 1.0 and at[0.3]["out_scope_refused"] == 0.0


def test_all_found_at_for_type_b(stub):
    stub[("b", "R3_hybrid")] = [_chunk(TT, "4"), _chunk(ND, "1"), _chunk(ND, "16")]
    qs = [{"id": "b1", "question": "b", "loai": "b", "expected_doc": TT, "expected_dieu": "4",
           "also_expected": [{"doc": ND, "dieu": "16"}]}]
    rec = rag.run_rag(qs, ["R3_hybrid"])[0]
    assert rec["rank"] == 1 and rec["all_found_at"] == 3
    assert rag.summarize_rag([rec])["R3_hybrid"]["b"]["all@5"] == 1.0


def test_missing_expected_gives_zero(stub):
    stub[("q", "R2_dense")] = []
    qs = [{"id": "x", "question": "q", "loai": "a", "expected_doc": ND, "expected_dieu": "9"}]
    m = rag.summarize_rag(rag.run_rag(qs, ["R2_dense"]))["R2_dense"]["a"]
    assert m["hit@5"] == 0.0 and m["mrr"] == 0.0


def test_type_b_and_date_question_file_is_well_formed():
    import json
    from pathlib import Path

    rows = [json.loads(l) for l in Path("eval/regulation_questions.nd254_b.jsonl").read_text(encoding="utf-8").splitlines()
            if l.strip()]
    assert len({r["id"] for r in rows}) == len(rows) == 24
    assert {r["loai"] for r in rows} == {"b", "ngay"}
    assert all(r["also_expected"] for r in rows if r["loai"] == "b")
    assert all(r["expected_doc"] in (ND, TT) and r["expected_dieu"] for r in rows)
