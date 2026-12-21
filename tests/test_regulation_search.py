import pytest
from mcp.server.fastmcp.exceptions import ToolError

from tests.test_ingest import FakeEmbeddings

RULES = """Nghị định TEST
Điều 1. Thời điểm lập hóa đơn
1. Thời điểm lập hóa đơn đối với bán hàng hóa là thời điểm chuyển giao quyền sở hữu.
2. Thời điểm lập hóa đơn đối với cung cấp dịch vụ là thời điểm hoàn thành việc cung cấp dịch vụ.
Điều 2. Bảo quản hóa đơn
1. Hóa đơn điện tử được bảo quản, lưu trữ bằng phương tiện điện tử.
"""


class KeywordReranker:
    """Fake cross-encoder: share of query words found in the passage (0..1)."""

    def predict(self, pairs):
        out = []
        for query, text in pairs:
            words = set(query.lower().split())
            out.append(len(words & set(text.lower().split())) / len(words))
        return out


@pytest.fixture
def regulation(tmp_path, monkeypatch):
    monkeypatch.setenv("VECTOR_STORE_DIR", str(tmp_path / "rag"))
    monkeypatch.setenv("EMBED_MODEL", "fake-embed")
    monkeypatch.setenv("RAG_MIN_SCORE", "0.7")

    import ingest
    from servers import regulation

    monkeypatch.setattr(ingest, "build_embeddings", lambda model_name: FakeEmbeddings())
    monkeypatch.setattr(regulation, "build_embeddings", lambda model_name: FakeEmbeddings())
    monkeypatch.setattr(regulation, "build_reranker", lambda model_name: KeywordReranker())
    regulation._cache.clear()

    events = []
    monkeypatch.setattr(regulation, "log_event", lambda event, **f: events.append({"event": event, **f}))

    source = tmp_path / "ND_TEST.txt"
    source.write_text(RULES, encoding="utf-8")
    ingest.ingest_file(str(source))
    return regulation, events, ingest, source


def test_search_rules_returns_reranked_hits_and_logs_top5(regulation):
    reg, events, _, _ = regulation

    results = reg.search_rules("thời điểm lập hóa đơn cung cấp dịch vụ", top_k=5)

    assert results[0]["chunk_id"] == "ND_TEST:1:2"
    assert {"source", "van_ban", "dieu", "khoan", "chunk_id", "text", "score", "sua_doi", "sua_doi_boi", "bai_bo",
            "dan_chieu"} == set(results[0])
    assert all(r["score"] >= 0.7 for r in results)
    top5 = next(e for e in events if e["event"] == "rag_top5")
    assert {"chunk_id", "rerank", "kept", "bm25_rank", "dense_rank"} <= set(top5["items"][0])
    # Below-threshold items are logged with kept=false, not returned.
    assert any(not item["kept"] for item in top5["items"])
    assert len(top5["items"]) > len(results)


def test_search_rules_out_of_scope_raises_no_result(regulation):
    reg, events, _, _ = regulation

    with pytest.raises(ToolError, match="NO_RESULT"):
        reg.search_rules("giá vàng hôm nay bao nhiêu", top_k=5)
    assert any(e["event"] == "rag_top5" for e in events)


def test_search_rules_missing_index_raises_no_index(regulation, tmp_path, monkeypatch):
    reg, _, _, _ = regulation
    monkeypatch.setenv("VECTOR_STORE_DIR", str(tmp_path / "empty"))

    with pytest.raises(ToolError, match="NO_INDEX"):
        reg.search_rules("hóa đơn", top_k=5)


def test_search_rules_rejects_bad_input(regulation):
    reg, _, _, _ = regulation

    with pytest.raises(ToolError, match="BAD_REQUEST"):
        reg.search_rules("   ", top_k=5)
    with pytest.raises(ToolError, match="BAD_REQUEST"):
        reg.search_rules("hóa đơn", top_k=0)


def test_search_rules_reloads_after_reingest(regulation):
    reg, _, ingest, source = regulation
    reg.search_rules("thời điểm lập hóa đơn cung cấp dịch vụ", top_k=5)

    source.write_text(RULES + "Điều 3. Hóa đơn bán tài sản công\n1. Hóa đơn bán tài sản công do Bộ Tài chính phát hành.\n", encoding="utf-8")
    ingest.ingest_file(str(source))

    results = reg.search_rules("hóa đơn bán tài sản công", top_k=5)
    assert results[0]["chunk_id"] == "ND_TEST:3:1"


def test_doc_without_number_gets_no_links(regulation):
    reg, _, _, _ = regulation
    hit = reg.search_rules("thời điểm lập hóa đơn cung cấp dịch vụ", top_k=5)[0]
    assert (hit["sua_doi"], hit["sua_doi_boi"], hit["bai_bo"]) == ([], [], None)


BASE = """NGHỊ ĐỊNH
Điều 1. Thời điểm lập hóa đơn
1. Thời điểm lập hóa đơn bán hàng hóa là thời điểm chuyển giao quyền sở hữu.
2. Thời điểm lập hóa đơn cung cấp dịch vụ là thời điểm hoàn thành dịch vụ.
Điều 2. Lưu trữ hóa đơn
1. Hóa đơn giấy lưu trữ mười năm tại kho.
Điều 3. Xử lý hóa đơn sai sót
Hóa đơn sai sót phải lập hóa đơn điều chỉnh.
"""
AMENDING = """NGHỊ ĐỊNH
Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 9/2020/NĐ-CP
1. Sửa đổi, bổ sung khoản 2 Điều 1 như sau:
“2. Thời điểm lập hóa đơn cung cấp dịch vụ là thời điểm thu tiền.”
2. Sửa đổi, bổ sung Điều 3 như sau:
“Hóa đơn sai sót xử lý theo hóa đơn thay thế.”
Điều 2. Bãi bỏ một số quy định của Nghị định số 9/2020/NĐ-CP
1. Bãi bỏ khoản 1 Điều 2.
"""


def _setup(tmp_path, monkeypatch, files, max_chars=None):
    monkeypatch.setenv("VECTOR_STORE_DIR", str(tmp_path / "rag"))
    monkeypatch.setenv("EMBED_MODEL", "fake-embed")
    monkeypatch.setenv("RAG_MIN_SCORE", "0.7")
    if max_chars:
        monkeypatch.setenv("RAG_MAX_CHUNK_CHARS", str(max_chars))

    import ingest
    from servers import regulation

    monkeypatch.setattr(ingest, "build_embeddings", lambda model_name: FakeEmbeddings())
    monkeypatch.setattr(regulation, "build_embeddings", lambda model_name: FakeEmbeddings())
    monkeypatch.setattr(regulation, "build_reranker", lambda model_name: KeywordReranker())
    regulation._cache.clear()
    events = []
    monkeypatch.setattr(regulation, "log_event", lambda event, **f: events.append({"event": event, **f}))
    for name, text in files:  # in the given order
        (tmp_path / name).write_text(text, encoding="utf-8")
        ingest.ingest_file(str(tmp_path / name))
    return regulation, events


@pytest.fixture
def amended(tmp_path, monkeypatch):
    # Amending decree ingested before the base one: links must not depend on order.
    return _setup(tmp_path, monkeypatch, [("10_2025_ND-CP_2.txt", AMENDING), ("9_2020_ND-CP_1.txt", BASE)])


def by_id(results, chunk_id):
    hits = [r for r in results if r["chunk_id"] == chunk_id]
    assert hits, f"{chunk_id} not in {[r['chunk_id'] for r in results]}"
    return hits[0]


def test_amended_khoan_carries_amending_text(amended):
    reg, _ = amended
    hit = by_id(reg.search_rules("thời điểm lập hóa đơn cung cấp dịch vụ", top_k=5), "9_2020_ND-CP_1:1:2")
    (link,) = hit["sua_doi_boi"]
    assert {k: v for k, v in link.items() if k != "text"} == {
        "van_ban": "Nghị định 10/2025/NĐ-CP", "dieu": "1", "khoan": "1",
        "chunk_ids": ["10_2025_ND-CP_2:1:1"], "pham_vi": "khoản 2",
    }
    assert "thời điểm thu tiền" in link["text"]
    assert hit["bai_bo"] is None
    assert hit["sua_doi"] == []


def test_unaffected_khoan_has_no_links(amended):
    reg, _ = amended
    hit = by_id(reg.search_rules("thời điểm lập hóa đơn bán hàng hóa", top_k=5), "9_2020_ND-CP_1:1:1")
    assert (hit["sua_doi_boi"], hit["bai_bo"]) == ([], None)


def test_repealed_khoan_has_bai_bo(amended):
    reg, _ = amended
    hit = by_id(reg.search_rules("hóa đơn giấy lưu trữ mười năm", top_k=5), "9_2020_ND-CP_1:2:1")
    assert hit["bai_bo"] == "bị bãi bỏ bởi Nghị định 10/2025/NĐ-CP, Điều 2, Khoản 1"
    assert hit["sua_doi_boi"] == []


def test_whole_dieu_amendment_matches_khoan_0(amended):
    reg, _ = amended
    hit = by_id(reg.search_rules("hóa đơn sai sót phải lập", top_k=5), "9_2020_ND-CP_1:3:0")
    assert [l["pham_vi"] for l in hit["sua_doi_boi"]] == ["cả Điều"]
    assert hit["sua_doi_boi"][0]["chunk_ids"] == ["10_2025_ND-CP_2:1:2"]


def test_amending_chunk_exposes_sua_doi(amended):
    reg, _ = amended
    hit = by_id(reg.search_rules("bổ sung khoản 2 điều 1 như", top_k=5), "10_2025_ND-CP_2:1:1")
    assert hit["sua_doi"] == [{"dieu": "1", "khoan": "2", "diem": None, "loai": "sua_doi"}]


def test_annotation_keeps_order_count_and_logs_amended(amended):
    reg, events = amended
    results = reg.search_rules("thời điểm lập hóa đơn cung cấp dịch vụ", top_k=5)
    scores = [r["score"] for r in results]
    assert scores == sorted(scores, reverse=True) and len(results) <= 5
    items = {i["chunk_id"]: i for i in next(e for e in events if e["event"] == "rag_top5")["items"]}
    assert all("amended" in i for i in items.values())
    assert items["9_2020_ND-CP_1:1:2"]["amended"] is True
    assert items["9_2020_ND-CP_1:1:1"]["amended"] is False


LONG_AMENDING = (
    "NGHỊ ĐỊNH\n"
    "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 9/2020/NĐ-CP\n"
    "1. Sửa đổi, bổ sung khoản 1 Điều 2 như sau:\n“1. "
    + " ".join(f"Hóa đơn điện tử lưu trữ theo quy định mục {i}." for i in range(1, 25))
    + "”\n"
)


def test_sua_doi_boi_text_truncated_and_chunk_ids_complete(tmp_path, monkeypatch):
    reg, _ = _setup(tmp_path, monkeypatch, [("9_2020_ND-CP_1.txt", BASE), ("10_2025_ND-CP_2.txt", LONG_AMENDING)], max_chars=200)
    docs = reg._corpus(reg.Settings())["docs"]
    children = [d.metadata["chunk_id"] for d in docs if d.metadata["source"] == "10_2025_ND-CP_2" and d.metadata["khoan"] == "1"]
    assert len(children) >= 2
    hit = by_id(reg.search_rules("hóa đơn giấy lưu trữ mười năm", top_k=5), "9_2020_ND-CP_1:2:1")
    (link,) = hit["sua_doi_boi"]
    assert link["chunk_ids"] == children
    assert len(link["text"]) <= 200


POINT_AMENDING = (
    "NGHỊ ĐỊNH\n"
    "Điều 1. Hiệu lực\n1. Có hiệu lực từ ngày ký.\n"
    "Điều 2. Sửa đổi, bổ sung, bãi bỏ một số quy định của Nghị định số 9/2020/NĐ-CP\n"
    "1. Sửa đổi, bổ sung điểm a khoản 1 Điều 2; bãi bỏ điểm b khoản 1 Điều 2 như sau:\n“a) Lưu trữ điện tử.”\n"
)


def test_khoan_both_amended_and_point_repealed(tmp_path, monkeypatch):
    reg, _ = _setup(tmp_path, monkeypatch, [("9_2020_ND-CP_1.txt", BASE), ("10_2025_ND-CP_2.txt", POINT_AMENDING)])
    hit = by_id(reg.search_rules("hóa đơn giấy lưu trữ mười năm", top_k=5), "9_2020_ND-CP_1:2:1")
    assert [l["pham_vi"] for l in hit["sua_doi_boi"]] == ["khoản 1 (điểm a)"]
    assert hit["bai_bo"] == "điểm b bị bãi bỏ bởi Nghị định 10/2025/NĐ-CP, Điều 2, Khoản 1"


@pytest.mark.parametrize("device,want", [("cpu", {"device": "cpu"}), ("", {})])
def test_rag_device_passed_to_models(regulation, monkeypatch, device, want):
    reg, _, _, _ = regulation
    seen = []
    monkeypatch.setattr(reg, "build_embeddings", lambda model_name, **kw: (seen.append(kw), FakeEmbeddings())[1])
    monkeypatch.setattr(reg, "build_reranker", lambda model_name, **kw: (seen.append(kw), KeywordReranker())[1])
    monkeypatch.setenv("RAG_DEVICE", device)
    reg._cache.clear()
    reg.search_rules("thời điểm lập hóa đơn", top_k=3)
    assert seen == [want, want]


def test_server_env_passes_rag_device():
    from agent.mcp_client import server_env
    from config import Settings
    assert server_env("regulation", Settings(_env_file=None, rag_device="cpu"))["RAG_DEVICE"] == "cpu"


def test_rank_modes_return_ranked_chunks(regulation):
    reg, _, _, _ = regulation
    query = "thời điểm lập hóa đơn cung cấp dịch vụ"
    for mode in reg.RANK_MODES:
        ranked = reg.rank(query, mode)
        assert ranked, mode
        assert {"chunk_id", "van_ban", "dieu", "khoan", "text"} <= set(ranked[0]), mode
    r3r = reg.rank(query, "R3r_hybrid_rerank")
    scores = [c["rerank"] for c in r3r]
    assert scores == sorted(scores, reverse=True)
    assert r3r[0]["chunk_id"] == "ND_TEST:1:2"
    assert "rerank" not in reg.rank(query, "R3_hybrid")[0]


def test_rank_unknown_mode(regulation):
    from core.errors import DomainError

    reg, _, _, _ = regulation
    with pytest.raises(DomainError) as exc:
        reg.rank("hóa đơn", "R9_magic")
    assert exc.value.code == "BAD_REQUEST"


REFERRING = """THÔNG TƯ
Điều 1. Đăng ký sử dụng
1. Người nộp thuế đăng ký sử dụng theo quy định tại khoản 2 Điều 1 Nghị định số 9/2020/NĐ-CP.
2. Cơ quan thuế thông báo chấp nhận đăng ký.
"""


@pytest.fixture
def referenced(tmp_path, monkeypatch):
    return _setup(tmp_path, monkeypatch, [("9_2020_ND-CP_1.txt", BASE), ("5_2026_TT-BTC_3.txt", REFERRING)])


def test_graph_neighbors_go_both_ways(referenced):
    reg, _ = referenced
    corpus = reg._corpus(reg.Settings())
    ids = [d.metadata["chunk_id"] for d in corpus["docs"]]
    tt, nd = next(i for i in ids if i.startswith("5_2026") and i.endswith(":1:1")), next(
        i for i in ids if i.startswith("9_2020") and i.endswith(":1:2"))
    neighbors = corpus["neighbors"]
    assert [ids[j] for j in neighbors[tt]] == [nd] and [ids[j] for j in neighbors[nd]] == [tt]


def test_r4_adds_the_referenced_khoan_and_reranks(referenced, monkeypatch):
    reg, _ = referenced
    store = reg._corpus(reg.Settings())["store"]
    monkeypatch.setattr(store, "similarity_search", lambda query, k: [])  # fake embeddings rank at random
    plain = reg.rank("người nộp thuế đăng ký sử dụng", "R3r_hybrid_rerank", n=1)
    graph = reg.rank("người nộp thuế đăng ký sử dụng", "R4_graphrag", n=1)
    target = next(c["chunk_id"] for c in graph if c["chunk_id"].startswith("9_2020") and c["chunk_id"].endswith(":1:2"))
    assert target not in {c["chunk_id"] for c in plain}
    assert next(c for c in graph if c["chunk_id"] == target)["graph_from"].startswith("5_2026")
    assert all("rerank" in c for c in graph) and graph == sorted(graph, key=lambda c: -c["rerank"])


def test_search_rules_brings_the_passages_a_hit_refers_to(referenced):  # h02: "không đúng quy định tại Điều 23"
    reg, _ = referenced
    hits = reg.search_rules("người nộp thuế đăng ký sử dụng theo quy định", top_k=1)
    assert hits[0]["chunk_id"].startswith("5_2026") and hits[0]["chunk_id"].endswith(":1:1")
    [ref] = hits[0]["dan_chieu"]
    assert ref["chunk_id"].startswith("9_2020") and ref["chunk_id"].endswith(":1:2") and ref["dieu"] == "1"
    assert set(ref) == {"van_ban", "dieu", "khoan", "chunk_id", "text"} and "hoàn thành dịch vụ" in ref["text"]


def test_a_reference_to_an_unnumbered_khoan_falls_back_to_its_dieu(tmp_path, monkeypatch):
    # BASE Điều 3 has no numbered khoản (one chunk, khoản 0); "khoản 1 Điều 3" still reaches it
    reg, _ = _setup(tmp_path, monkeypatch, [("9_2020_ND-CP_1.txt", BASE), ("5_2026_TT-BTC_3.txt", """THÔNG TƯ
Điều 1. Điều chỉnh hóa đơn
1. Người bán xử lý theo khoản 1 Điều 3 Nghị định số 9/2020/NĐ-CP.
""")])
    corpus = reg._corpus(reg.Settings())
    ids = [d.metadata["chunk_id"] for d in corpus["docs"]]
    tt = next(i for i in ids if i.startswith("5_2026") and i.endswith(":1:1"))
    assert [ids[j] for j in corpus["references"][tt]] == [next(i for i in ids if i.startswith("9_2020") and ":3:" in i)]
