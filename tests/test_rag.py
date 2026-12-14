from core.rag import build_chunk_id, normalize_text, rrf, split_dieu_khoan, tokenize_vi


def test_normalize_and_tokenize_vi():
    assert normalize_text("ho\u0301a \u0111\u01a1n") == "hóa đơn"
    toks = tokenize_vi("Hóa đơn GTGT")
    assert "hóa" in toks
    assert "hóa_đơn" in toks


def test_build_chunk_id_is_stable():
    assert build_chunk_id("ND70_2025", 4, 2) == "ND70_2025:4:2"
    assert build_chunk_id("ND70_2025", 4, 2, "a") == "ND70_2025:4:2:a"


def test_split_dieu_khoan_produces_structured_chunks():
    text = """
Điều 1. Phạm vi
Khoản 1. Quy định chung về hóa đơn.
Khoản 2. Áp dụng cho doanh nghiệp.
Điều 2. Nguyên tắc
Khoản 1. Hóa đơn phải hợp pháp.
""".strip()
    chunks = split_dieu_khoan(text, source="ND_TEST", van_ban="Nghị định TEST", max_chars=500)
    assert [c["chunk_id"] for c in chunks] == ["ND_TEST:1:1", "ND_TEST:1:2", "ND_TEST:2:1"]
    assert chunks[0]["dieu"] == "1"
    assert chunks[0]["ten_dieu"] == "Phạm vi"
    assert chunks[0]["khoan"] == "1"
    assert "Nghị định TEST, Điều 1 (Phạm vi), Khoản 1:" in chunks[0]["text"]


def test_rrf_fuses_by_chunk_id():
    a = [{"chunk_id": "x", "text": "X"}, {"chunk_id": "y", "text": "Y"}]
    b = [{"chunk_id": "y", "text": "Y"}, {"chunk_id": "x", "text": "X"}]
    fused = rrf(a, b)
    assert {item["chunk_id"] for item in fused} == {"x", "y"}


def test_split_dieu_khoan_includes_required_metadata_keys():
    text = """
Điều 1. Phạm vi
Khoản 1. Quy định chung về hóa đơn.
""".strip()
    chunks = split_dieu_khoan(text, source="ND_TEST", van_ban="Nghị định TEST", max_chars=500)
    assert len(chunks) == 1
    chunk = chunks[0]
    assert {"chunk_id", "text", "van_ban", "dieu", "ten_dieu", "khoan", "source", "extra"}.issubset(chunk.keys())
    assert chunk["source"] == "ND_TEST"
    assert chunk["van_ban"] == "Nghị định TEST"
    assert chunk["extra"] is None


def test_split_dieu_khoan_splits_long_khoan_by_point_markers():
    text = """
Điều 1. Phạm vi
Khoản 1. Nội dung chính như sau:
a) Điểm thứ nhất quy định về hóa đơn điện tử.
b) Điểm thứ hai quy định về chứng từ kế toán.
c) Điểm thứ ba quy định về lưu trữ hồ sơ.
""".strip()
    chunks = split_dieu_khoan(text, source="ND_TEST", van_ban="Nghị định TEST", max_chars=120)
    assert len(chunks) == 3
    assert [c["chunk_id"] for c in chunks] == [
        "ND_TEST:1:1:a",
        "ND_TEST:1:1:b",
        "ND_TEST:1:1:c",
    ]
    assert all(c["dieu"] == "1" and c["khoan"] == "1" and c["ten_dieu"] == "Phạm vi" for c in chunks)
    assert all("Nghị định TEST, Điều 1 (Phạm vi), Khoản 1:" in c["text"] for c in chunks)
    # Content preserved and normal-case chunks stay within bound.
    joined = " ".join(c["text"] for c in chunks)
    for phrase in ["Nội dung chính như sau", "Điểm thứ nhất", "Điểm thứ hai", "Điểm thứ ba"]:
        assert phrase in joined
    assert all(len(c["text"]) <= 120 for c in chunks)


def test_split_dieu_khoan_splits_long_khoan_by_sentences():
    text = """
Điều 2. Nguyên tắc
Khoản 1. Câu thứ nhất khá dài để kiểm tra chia nhỏ. Câu thứ hai cũng khá dài để buộc phải chia. Câu thứ ba tiếp tục như vậy.
""".strip()
    chunks = split_dieu_khoan(text, source="ND_TEST", van_ban="Nghị định TEST", max_chars=120)
    assert len(chunks) >= 2
    assert all(c["chunk_id"].startswith("ND_TEST:2:1:") for c in chunks)
    suffixes = [c["chunk_id"].rsplit(":", 1)[-1] for c in chunks]
    assert suffixes[0] == "a"
    assert len(suffixes) == len(set(suffixes))
    assert all(c["dieu"] == "2" and c["khoan"] == "1" for c in chunks)
    assert all("Điều 2 (Nguyên tắc), Khoản 1:" in c["text"] for c in chunks)
    # Content preserved and normal-case chunks stay within bound.
    joined = " ".join(c["text"] for c in chunks)
    for phrase in ["Câu thứ nhất", "Câu thứ hai", "Câu thứ ba"]:
        assert phrase in joined
    assert all(len(c["text"]) <= 120 for c in chunks)


def test_rrf_prefers_higher_ranked_items_and_is_deterministic():
    a = [{"chunk_id": "best", "text": "B"}, {"chunk_id": "mid", "text": "M"}]
    b = [{"chunk_id": "best", "text": "B"}, {"chunk_id": "other", "text": "O"}]
    fused1 = rrf(a, b)
    fused2 = rrf(a, b)
    assert [c["chunk_id"] for c in fused1] == [c["chunk_id"] for c in fused2]
    assert fused1[0]["chunk_id"] == "best"
    assert {c["chunk_id"] for c in fused1} == {"best", "mid", "other"}
    assert all("rrf_score" in c for c in fused1)


def test_split_dieu_khoan_does_not_split_on_inline_point_references():
    # Long khoan containing inline point refs (not list markers).
    text = """
Điều 3. Giải thích
Khoản 1. Doanh nghiệp phải thực hiện theo điểm a) và điểm b) của quy định này khi lập hóa đơn. Trường hợp khác cần xem điểm c) để xác định nghĩa vụ cụ thể cho từng trường hợp.
""".strip()
    chunks = split_dieu_khoan(text, source="ND_TEST", van_ban="Nghị định TEST", max_chars=120)

    # Must NOT split on inline references.
    assert any("điểm a) và điểm b)" in c["text"] for c in chunks)
    joined = " ".join(c["text"] for c in chunks)
    assert "điểm a)" in joined
    assert "điểm b)" in joined
    assert "điểm c)" in joined
    assert all(c["chunk_id"].startswith("ND_TEST:3:1") for c in chunks)
    # No fake point-marker chunk ids from inline refs.
    assert not any(c["chunk_id"].endswith(":b") and "b) của quy định" in c["text"] for c in chunks)


def test_split_dieu_khoan_real_decree_numbering_and_appendix():
    # Real decrees number khoản "1." at line start; amending decrees quote other
    # decrees' khoản out of sequence; forms appendix follows the last Điều.
    text = """NGHỊ ĐỊNH
Điều 1. Sửa đổi, bổ sung
1. Sửa đổi khoản 2 Điều 4 như sau:
“2. Khi khấu trừ thuế thu nhập cá nhân.”
2.\t Bổ sung điểm e như sau:
a) điểm a
Điều 2. Hiệu lực
Nghị định này quy định như sau:
1. Có hiệu lực từ ngày 01 tháng 6 năm 2025.
2. Bộ trưởng hướng dẫn thi hành.
PHỤ LỤC IA
1. Tên tổ chức: ......
"""
    chunks = split_dieu_khoan(text, source="70_2025_ND-CP", van_ban="Nghị định 70/2025/NĐ-CP", max_chars=500)

    assert [(c["dieu"], c["khoan"]) for c in chunks] == [("1", "1"), ("1", "2"), ("2", "1"), ("2", "2")]
    assert "Khi khấu trừ thuế" in chunks[0]["text"]  # quoted "2." stays in khoản 1
    assert "điểm a" in chunks[1]["text"]
    assert "quy định như sau" in chunks[2]["text"]  # lead-in kept with khoản 1
    assert "Tên tổ chức" not in chunks[-1]["text"]
    assert len({c["chunk_id"] for c in chunks}) == len(chunks)


def test_ensure_unique_suffixes_avoids_generated_collisions():
    from core.rag import _ensure_unique_suffixes

    parts = [("b", "1"), ("ba", "2"), ("bb", "3"), ("b", "4"), (None, "5"), (None, "6")]
    suffixes = [s for s, _ in _ensure_unique_suffixes(parts)]
    assert len(set(suffixes)) == len(suffixes)
    assert suffixes[:3] == ["b", "ba", "bb"]


def test_split_dieu_khoan_indexes_prose_appendix_and_skips_forms():
    text = """THÔNG TƯ
Điều 1. Hiệu lực
1. Có hiệu lực từ ngày 01 tháng 7 năm 2026.
PHỤ LỤC I
KÝ HIỆU MẪU, KÝ HIỆU HÓA ĐƠN
(Kèm theo Thông tư số 91/2026/TT-BTC ngày 30 tháng 6 năm 2026)
1. Ký hiệu mẫu hóa đơn điện tử:
- Số 1: hóa đơn giá trị gia tăng;
2. Ký hiệu hóa đơn gồm 6 ký tự.
PHỤ LỤC II
CÁC MẪU THÔNG BÁO
Tên người nộp thuế: ..........
Mã số thuế: ..........
Địa chỉ: ..........
PHỤ LỤC
NỘI DUNG CỦA HÓA ĐƠN
Số hóa đơn có tối đa 8 chữ số.
"""
    chunks = split_dieu_khoan(text, source="91_2026_TT-BTC", van_ban="Thông tư 91/2026/TT-BTC", max_chars=500)

    assert [(c["dieu"], c["khoan"]) for c in chunks] == [
        ("1", "1"), ("Phụ lục I", "1"), ("Phụ lục I", "2"), ("Phụ lục", "0"),
    ]
    pl1 = chunks[1]
    assert pl1["ten_dieu"] == "Ký hiệu mẫu, ký hiệu hóa đơn"
    assert pl1["text"].startswith("Thông tư 91/2026/TT-BTC, Phụ lục I (Ký hiệu mẫu, ký hiệu hóa đơn), Mục 1: ")
    assert "Số 1: hóa đơn giá trị gia tăng" in pl1["text"] and "Kèm theo" not in pl1["text"]
    assert not any("Mã số thuế" in c["text"] for c in chunks)  # form appendix skipped
    assert chunks[3]["text"].endswith("Phụ lục (Nội dung của hóa đơn): Số hóa đơn có tối đa 8 chữ số.")
    assert len({c["chunk_id"] for c in chunks}) == len(chunks)
