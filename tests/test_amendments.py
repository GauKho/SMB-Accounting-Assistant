import pytest
from core.amendments import amendment_map, doc_number, parse_amendment
from core.rag import iter_dieu

S, B, X = "sua_doi", "bo_sung", "bai_bo"

def targets(heading):
    return {(t["dieu"], t["khoan"], t["diem"], t["loai"]) for t in parse_amendment(heading)}

# 44 câu dẫn thật của NĐ 70/2025 (Điều 1 khoản 1–40, Điều 2 khoản 1–4), chép nguyên văn.
CASES = [
    ("Bổ sung điểm e vào khoản 1 Điều 2 như sau:", {("2", "1", "e", B)}),
    ("Bổ sung điểm c, điểm d vào khoản 2; sửa đổi, bổ sung khoản 5, khoản 11, khoản 12 và bổ sung khoản 14 vào Điều 3 như sau:",
     {("3", "2", "c", B), ("3", "2", "d", B), ("3", "5", None, S), ("3", "11", None, S), ("3", "12", None, S), ("3", "14", None, B)}),
    ("Sửa đổi, bổ sung khoản 1, khoản 2, khoản 3, khoản 6, khoản 7 và bổ sung khoản 9 vào Điều 4 như sau:",
     {("4", k, None, S) for k in ("1", "2", "3", "6", "7")} | {("4", "9", None, B)}),
    ("Sửa đổi, bổ sung khoản 2 Điều 5 như sau:", {("5", "2", None, S)}),
    ("Bổ sung điểm đ vào khoản 1, sửa đổi, bổ sung điểm b khoản 2, bổ sung khoản 2a vào sau khoản 2 và sửa đổi, bổ sung khoản 3 Điều 8 như sau:",
     {("8", "1", "đ", B), ("8", "2", "b", S), ("8", "2a", None, B), ("8", "3", None, S)}),
    ("Sửa đổi, bổ sung khoản 1, khoản 2, điểm a, điểm e, điểm l, điểm m, điểm n khoản 4 Điều 9 và bổ sung điểm p, điểm q, điểm r vào khoản 4 Điều 9 như sau:",
     {("9", "1", None, S), ("9", "2", None, S)} | {("9", "4", d, S) for d in "aelmn"} | {("9", "4", d, B) for d in "pqr"}),
    ("Sửa đổi, bổ sung khoản 5, điểm a khoản 6, khoản 9, điểm c khoản 14 Điều 10 và bổ sung điểm l vào khoản 14, bổ sung khoản 17 vào Điều 10 như sau:",
     {("10", "5", None, S), ("10", "6", "a", S), ("10", "9", None, S), ("10", "14", "c", S), ("10", "14", "l", B), ("10", "17", None, B)}),
    ("Sửa đổi tên Điều 11 và sửa đổi, bổ sung Điều 11 như sau:", {("11", None, None, S)}),
    ("Sửa đổi, bổ sung khoản 3 Điều 12 như sau:", {("12", "3", None, S)}),
    ("Sửa đổi, bổ sung khoản 2 và điểm c, điểm g khoản 3 Điều 13 như sau:",
     {("13", "2", None, S), ("13", "3", "c", S), ("13", "3", "g", S)}),
    ("Sửa đổi, bổ sung khoản 1, bổ sung khoản 1a vào sau khoản 1, sửa đổi, bổ sung khoản 2 và khoản 4 Điều 15 như sau:",
     {("15", "1", None, S), ("15", "1a", None, B), ("15", "2", None, S), ("15", "4", None, S)}),
    ("Sửa đổi, bổ sung khoản 1, khoản 2 Điều 16 như sau:", {("16", "1", None, S), ("16", "2", None, S)}),
    ("Sửa đổi tên Điều 19 và sửa đổi, bổ sung Điều 19 như sau:", {("19", None, None, S)}),
    ("Sửa đổi tên Điều 22, sửa đổi, bổ sung khoản 3 và bổ sung khoản 6 vào Điều 22 như sau:",
     {("22", "3", None, S), ("22", "6", None, B)}),
    ("Bổ sung Điều 22a vào sau Điều 22 như sau:", {("22a", None, None, B)}),
    ("Sửa đổi, bổ sung khoản 1 Điều 30 như sau:", {("30", "1", None, S)}),
    ("Sửa đổi, bổ sung Điều 31 như sau:", {("31", None, None, S)}),
    ("Sửa đổi, bổ sung khoản 1, điểm k khoản 2 và khoản 3 Điều 32 như sau:",
     {("32", "1", None, S), ("32", "2", "k", S), ("32", "3", None, S)}),
    ("Bổ sung Điều 32a vào sau Điều 32 như sau:", {("32a", None, None, B)}),
    ("Sửa đổi, bổ sung khoản 1 và khoản 3 Điều 33 như sau:", {("33", "1", None, S), ("33", "3", None, S)}),
    ("Sửa đổi tên Điều 34 và sửa đổi, bổ sung Điều 34 như sau:", {("34", None, None, S)}),
    ("Bổ sung Điều 34a và Điều 34b vào sau Điều 34 như sau:", {("34a", None, None, B), ("34b", None, None, B)}),
    ("Sửa đổi, bổ sung khoản 1 Điều 35 như sau:", {("35", "1", None, S)}),
    ("Sửa đổi, bổ sung khoản 1, khoản 2 và khoản 4 Điều 36 như sau:", {("36", k, None, S) for k in ("1", "2", "4")}),
    ("Sửa đổi, bổ sung khoản 2 Điều 38 như sau:", {("38", "2", None, S)}),
    ("Bổ sung điểm g vào khoản 3 Điều 39 như sau:", {("39", "3", "g", B)}),
    ("Sửa đổi, bổ sung khoản 1 Điều 40 như sau:", {("40", "1", None, S)}),
    ("Sửa đổi, bổ sung khoản 2 Điều 46 như sau:", {("46", "2", None, S)}),
    ("Sửa đổi, bổ sung Điều 47 như sau:", {("47", None, None, S)}),
    ("Sửa đổi tên Điều 48 và sửa đổi, bổ sung Điều 48 như sau:", {("48", None, None, S)}),
    ("Sửa đổi tên Điều 49 và sửa đổi, bổ sung Điều 49 như sau:", {("49", None, None, S)}),
    ("Sửa đổi, bổ sung khoản 1, khoản 3 Điều 50 như sau:", {("50", "1", None, S), ("50", "3", None, S)}),
    ("Sửa đổi, bổ sung khoản 5 Điều 52 như sau:", {("52", "5", None, S)}),
    ("Sửa đổi, bổ sung khoản 1 và khoản 4 Điều 53 như sau:", {("53", "1", None, S), ("53", "4", None, S)}),
    ("Sửa đổi, bổ sung Điều 54 như sau:", {("54", None, None, S)}),
    ("Sửa đổi tên Điều 56 và sửa đổi, bổ sung Điều 56 như sau:", {("56", None, None, S)}),
    ("Bổ sung Điều 57a vào sau Điều 57 như sau:", {("57a", None, None, B)}),
    ("Sửa đổi, bổ sung khoản 3 Điều 58 như sau:", {("58", "3", None, S)}),
    ("Bổ sung khoản 2a vào sau khoản 2 Điều 60 như sau:", {("60", "2a", None, B)}),
    ("Sửa đổi, bổ sung Điều 61 như sau:", {("61", None, None, S)}),
    ("Bổ sung Mẫu số 01/BK-ĐCTT, Mẫu số 01/TH-DT, Mẫu số 04/SS-CTĐT vào Phụ lục IA; bổ sung Mẫu số 01/TB-NSD vào Phụ lục IB ban hành kèm theo Nghị định này.", set()),
    ("Sửa đổi, bổ sung Mẫu số 01/ĐKTĐ-HĐĐT, Mẫu số 04/SS-HĐĐT, Mẫu số 06/ĐN-PSĐT, Mẫu số 01/TH-HĐĐT, Mẫu số BC26/BLĐT, Mẫu số 01/ĐKTĐ-CTĐT tại Phụ lục IA, Mẫu số 01/TB-TNĐT, Mẫu số 01/TB-ĐKĐT, Mẫu số 01/TB-SSĐT, Mẫu số 01/TB-KTDL, Mẫu số 01/TB-KTT tại Phụ lục IB, Mẫu số 03/TNCN tại Phụ lục III ban hành kèm theo Nghị định này.", set()),
    ("Thay thế cụm từ “hộ, cá nhân kinh doanh” bằng cụm từ “hộ kinh doanh, cá nhân kinh doanh” tại Điều 2, khoản 4 Điều 4, Điều 14, Điều 17, Điều 23, Điều 25, Điều 27, Điều 29 Nghị định số 123/2020/NĐ-CP.", set()),
    ("Bãi bỏ khoản 10 Điều 3; điểm g khoản 4 Điều 9; khoản 2 Điều 33; Điều 37; khoản 2 Điều 50; Điều 51; khoản 3, khoản 4 Điều 52; khoản 5 Điều 53.",
     {("3", "10", None, X), ("9", "4", "g", X), ("33", "2", None, X), ("37", None, None, X), ("50", "2", None, X),
      ("51", None, None, X), ("52", "3", None, X), ("52", "4", None, X), ("53", "5", None, X)}),
]

def test_cases_cover_all_44_headings():
    assert len(CASES) == 44

@pytest.mark.parametrize("heading,expected", CASES, ids=[f"h{i+1:02d}" for i in range(len(CASES))])
def test_parse_amendment_real_nd70_headings(heading, expected):
    assert targets(heading) == expected

def test_parse_amendment_ignores_non_amendment_text():
    assert parse_amendment("Nghị định này có hiệu lực thi hành từ ngày 01 tháng 6 năm 2025.") == []
    assert parse_amendment("") == []

def test_doc_number():
    assert doc_number("Nghị định 123/2020/NĐ-CP") == "123/2020/NĐ-CP"
    assert doc_number("Sửa đổi, bổ sung một số điều của Nghị định số 123/2020/NĐ-CP ngày 19 tháng 10 năm 2020") == "123/2020/NĐ-CP"
    assert doc_number("ND_TEST") is None
    assert doc_number(None) is None


AMENDING = """NGHỊ ĐỊNH
Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 9/2020/NĐ-CP ngày 1 tháng 1 năm 2020
1. Sửa đổi, bổ sung khoản 2 Điều 1 như sau:
“2. Nội dung mới của khoản 2.”
2. Bổ sung Điều 3a vào sau Điều 3 như sau:
“Điều 3a. Điều mới”
Điều 2. Sửa đổi, bổ sung mẫu, bãi bỏ một số quy định của Nghị định số 9/2020/NĐ-CP
1. Bãi bỏ khoản 1 Điều 2.
Điều 3. Hiệu lực thi hành
1. Sửa đổi, bổ sung khoản 9 Điều 9 như sau: (không thuộc Điều nhắc văn bản đích)
PHỤ LỤC IA
1. Sửa đổi, bổ sung khoản 7 Điều 7 như sau:
"""


def test_amendment_map_keys_targets_and_scope():
    m = amendment_map(AMENDING)
    assert set(m) == {("1", "1"), ("1", "2"), ("2", "1")}
    assert m[("1", "1")] == {
        "van_ban_dich": "9/2020/NĐ-CP",
        "targets": [{"dieu": "1", "khoan": "2", "diem": None, "loai": "sua_doi"}],
    }
    assert m[("1", "2")]["targets"] == [
        {"dieu": "3a", "khoan": None, "diem": None, "loai": "bo_sung"}
    ]
    assert m[("2", "1")]["targets"] == [
        {"dieu": "2", "khoan": "1", "diem": None, "loai": "bai_bo"}
    ]


def test_amendment_map_plain_decree_is_empty():
    assert amendment_map("Điều 1. Phạm vi\n1. Nghị định này quy định về hóa đơn.\n") == {}


def test_iter_dieu_preserves_article_scan_and_appendix_boundary():
    source = "Điều 1. Phạm vi\n1. Nội dung.\nĐiều 2. Hiệu lực\n1. Nội dung.\nPHỤ LỤC IA\n1. Phụ lục"
    assert iter_dieu(source) == [
        ("1", "Phạm vi", "\n1. Nội dung.\n"),
        ("2", "Hiệu lực", "\n1. Nội dung.\n"),
    ]
