# Liên kết sửa đổi NĐ 70 → NĐ 123 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `search_rules` cho biết khoản NĐ 123 nào đã bị NĐ 70 sửa/bổ sung/bãi bỏ và kèm nội dung khoản sửa đổi, bằng cách đọc câu dẫn của văn bản sửa đổi lúc ingest và tra ngược lúc tìm kiếm.

**Architecture:** `core/amendments.py` (thuần) đọc câu dẫn khoản thành danh sách Target và dựng `amendment_map` từ văn bản gốc. `ingest.py` gắn Target vào metadata chunk của văn bản sửa đổi. `servers/regulation.py` dựng bảng tra ngược khi nạp corpus và thêm ba trường vào kết quả sau rerank; xếp hạng, ngưỡng, `top_k`, `NO_RESULT` giữ nguyên.

**Tech Stack:** Python 3.11, regex stdlib, LangChain FAISS + SQLRecordManager (đã có), FastMCP (mcp 1.30), pytest; python-docx cho proposal.

**Spec:** `docs/superpowers/specs/2026-12-12-nd70-amendment-links-design.md`

## Global Constraints

- `core/` thuần, tất định; không import MCP/FAISS/model.
- `regulation-mcp` chỉ đọc `data/rag`; liên kết dựng lại khi `corpus_version` đổi, cùng lúc nạp FAISS/BM25.
- Test không tải model: dùng `FakeEmbeddings` (`tests/test_ingest.py`) và `KeywordReranker` (`tests/test_regulation_search.py`).
- `data/` không có trong repo: test dùng chuỗi chép vào test, không đọc docx.
- Chunk không có Target **không** có khóa `sua_doi`/`sua_doi_van_ban` (tránh embed lại NĐ 123); server đọc bằng `.get()`.
- Chia chunk, `chunk_id`, rerank, ngưỡng `rag_min_score`, `top_k`, `NO_RESULT` không đổi.
- Không làm: câu "Thay thế cụm từ …", hiệu lực theo ngày, thay/gộp chunk, kết quả ngoài `top_k`, GraphRAG.
- Workspace không phải git repo: bước "commit" = ghi tiến độ vào `.superpowers/sdd/2026-12-09-phase1-standalone-rag/progress.md` (ruling đã có của Phase 1).
- Chạy test: `.\.venv\Scripts\python -m pytest ...` từ `D:\ai_agent`. Toàn bộ suite hiện 59 passed; mỗi task kết thúc với full suite xanh.
- Proposal: sửa cả `.md` và `.docx` (docx sửa tại chỗ bằng python-docx, giữ style), ghi Phụ lục B.

## Review Focus

1. **Thứ tự ingest ngược** (NĐ 70 nạp trước NĐ 123) phải vẫn ra liên kết, vì tra ngược làm ở server. → test `test_links_work_when_amending_doc_ingested_first` (Task 4).
2. **Ingest lại NĐ 123 sau thay đổi** không được embed lại chunk nào. → test `test_reingest_plain_doc_after_feature_skips_all` (Task 3).
3. **Khoản sửa đổi rất dài** (NĐ 70 Điều 1 khoản 13 viết lại cả Điều 19, nhiều chunk con): `text` trong `sua_doi_boi` phải bị cắt ở `rag_max_chunk_chars`, `chunk_ids` đủ. → test `test_sua_doi_boi_text_truncated_and_chunk_ids_complete` (Task 4).
4. **Cùng một khoản vừa bị sửa vừa bị bãi bỏ một điểm** (NĐ 123 Điều 9 khoản 4: điểm a,e… sửa; điểm g bãi bỏ): cả `sua_doi_boi` và `bai_bo` cùng có. → test `test_khoan_both_amended_and_point_repealed` (Task 4) và kiểm trên dữ liệu thật (Task 5).
5. **`van_ban` không có số hiệu** (tên file không theo mẫu, ví dụ `ND_TEST.txt`): không có liên kết, không lỗi. → test `test_doc_without_number_gets_no_links` (Task 4); `doc_number` trả `None` (Task 1).

---

### Task 1: Đọc câu dẫn sửa đổi (`parse_amendment`, `doc_number`)

**Files:**
- Create: `core/amendments.py`
- Test: `tests/test_amendments.py`

**Interfaces:**
- Produces:
  - `class Target(TypedDict)`: `dieu: str`, `khoan: str | None`, `diem: str | None`, `loai: Literal["sua_doi", "bo_sung", "bai_bo"]`
  - `parse_amendment(heading: str) -> list[Target]` — thứ tự theo thứ tự xuất hiện; `[]` nếu không phải câu sửa đổi/bổ sung/bãi bỏ Điều/khoản.
  - `doc_number(text: str | None) -> str | None` — số hiệu văn bản trong chuỗi, ví dụ `"Nghị định 123/2020/NĐ-CP"` → `"123/2020/NĐ-CP"`, `"… Nghị định số 123/2020/NĐ-CP ngày 19…"` → `"123/2020/NĐ-CP"`; không có → `None`.

- [ ] **Step 1: Viết test thất bại**

`tests/test_amendments.py`, so sánh dạng tập tuple `(dieu, khoan, diem, loai)`:

```python
import pytest
from core.amendments import doc_number, parse_amendment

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
```

- [ ] **Step 2: Chạy test, xác nhận thất bại**

Run: `.\.venv\Scripts\python -m pytest tests/test_amendments.py -q`
Expected: FAIL (ModuleNotFoundError `core.amendments`).

- [ ] **Step 3: Viết `core/amendments.py`**

Thuật toán `parse_amendment` (test không tự quyết định được cách gán Điều cho đoạn không có Điều):
1. NFC-normalize; câu bắt đầu bằng "Thay thế" → `[]`.
2. Xóa mọi cụm `vào sau (khoản|Điều) <số>` (số có thể có hậu tố chữ thường).
3. Tách theo `;` thành đoạn. Đoạn không có `Điều <số>` mượn Điều của đoạn **kế sau** gần nhất có Điều (case "…vào khoản 2; sửa đổi … vào Điều 3"). Trong một đoạn, Điều đích là `Điều <số>` **cuối** đoạn.
4. Trong đoạn: quét trái→phải các token động từ (`sửa đổi(, bổ sung)?`/`sửa đổi tên` → `sua_doi`; `bổ sung` không đứng sau "sửa đổi, " → `bo_sung`; `bãi bỏ` → `bai_bo`; không phân biệt hoa thường), `điểm <x>` (x là một chữ cái, gồm `đ`), `khoản <số>[a-z]?`. Mỗi `điểm` chờ `khoản` kế tiếp; mỗi token lấy `loai` của động từ gần nhất phía trước (động từ của đoạn trước nếu đoạn chưa có).
5. Đoạn có Điều nhưng không có `khoản` → mỗi `Điều <số>` **khác nhau** trong đoạn (sau bước 2) là Target cả Điều (`khoan=None`) — case "Bổ sung Điều 34a và Điều 34b"; "Sửa đổi tên Điều 11 và sửa đổi, bổ sung Điều 11" ra **một** Target.
6. Cả câu không có `Điều <số>` (câu "… Mẫu số … Phụ lục …") hoặc không có động từ → `[]`. Kết quả cuối không có Target trùng.

`doc_number`: regex `\d+/\d{4}/[A-ZĐ]+(?:-[A-ZĐ]+)*` trên chuỗi NFC, lấy khớp đầu.

- [ ] **Step 4: Chạy test, xác nhận qua**

Run: `.\.venv\Scripts\python -m pytest tests/test_amendments.py -q` → 47 passed. Rồi full suite: `.\.venv\Scripts\python -m pytest -q` → xanh.

- [ ] **Step 5: Ghi tiến độ** (no git) vào `progress.md`: Task 1 xong, số test.

---

### Task 2: `amendment_map` từ văn bản gốc + tách Điều dùng chung

**Files:**
- Modify: `core/rag.py` (tách phần cắt Điều ra hàm dùng chung; `split_dieu_khoan` dùng lại)
- Modify: `core/amendments.py`
- Test: `tests/test_amendments.py`

**Interfaces:**
- Consumes: `parse_amendment`, `doc_number`, `Target` (Task 1).
- Produces:
  - `core.rag.iter_dieu(text: str) -> list[tuple[str, str, str]]` — `(dieu, ten_dieu, body)` trên văn bản đã `normalize_text`, cùng cắt `PHỤ LỤC` sau Điều cuối như `split_dieu_khoan` hiện tại. `split_dieu_khoan` gọi hàm này (hành vi không đổi).
  - `core.amendments.amendment_map(text: str) -> dict[tuple[str, str], Amendment]`, `class Amendment(TypedDict): van_ban_dich: str; targets: list[Target]`. Khóa `(dieu, khoan)` là chuỗi, khớp `chunk["dieu"]`, `chunk["khoan"]`. Chỉ Điều có `doc_number(ten_dieu)` khác `None`; chỉ khoản có `targets` khác rỗng. Câu dẫn = dòng đầu của khoản sau dấu mốc khoản (dùng `_sequential_khoan_matches`).

- [ ] **Step 1: Viết test thất bại** (thêm vào `tests/test_amendments.py`)

```python
from core.amendments import amendment_map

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
    assert m[("1", "1")] == {"van_ban_dich": "9/2020/NĐ-CP",
                             "targets": [{"dieu": "1", "khoan": "2", "diem": None, "loai": "sua_doi"}]}
    assert m[("1", "2")]["targets"] == [{"dieu": "3a", "khoan": None, "diem": None, "loai": "bo_sung"}]
    assert m[("2", "1")]["targets"] == [{"dieu": "2", "khoan": "1", "diem": None, "loai": "bai_bo"}]

def test_amendment_map_plain_decree_is_empty():
    assert amendment_map("Điều 1. Phạm vi\n1. Nghị định này quy định về hóa đơn.\n") == {}
```

(Dòng `“Điều 3a. Điều mới”` bắt đầu bằng dấu ngoặc kép nên không bị `_DIEU_RE` tách thành Điều; dòng `“2. …”` nằm ngoài thứ tự nên không thành khoản — đúng với dữ liệu thật.)

- [ ] **Step 2: Chạy test, xác nhận thất bại**

Run: `.\.venv\Scripts\python -m pytest tests/test_amendments.py -q` → FAIL (ImportError `amendment_map`).

- [ ] **Step 3: Thêm `iter_dieu` vào `core/rag.py`, cho `split_dieu_khoan` dùng; viết `amendment_map` trong `core/amendments.py`** (import `iter_dieu`, `_sequential_khoan_matches` từ `core.rag`).

- [ ] **Step 4: Chạy test, xác nhận qua**

Run: `.\.venv\Scripts\python -m pytest tests/test_amendments.py tests/test_rag.py -q` → xanh (test_rag xác nhận `split_dieu_khoan` không đổi). Full suite xanh.

- [ ] **Step 5: Ghi tiến độ.**

---

### Task 3: Ingest gắn metadata sửa đổi

**Files:**
- Modify: `ingest.py` (`_build_documents`, `ingest_file`)
- Test: `tests/test_ingest.py`

**Interfaces:**
- Consumes: `amendment_map(text)` (Task 2).
- Produces: metadata chunk FAISS. Chunk có `(dieu, khoan)` trong map thêm `sua_doi_van_ban: str` và `sua_doi: list[Target]` (list dict thuần); chunk khác **không có hai khóa**. `_build_documents(chunks: list[dict], amendments: dict[tuple[str, str], Amendment] | None = None) -> list[Document]`.

- [ ] **Step 1: Viết test thất bại** (thêm vào `tests/test_ingest.py`; dùng lại `FakeEmbeddings`, `monkeypatch` như các test hiện có)

```python
AMENDING_DOC = (
    "NGHỊ ĐỊNH\n"
    "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 9/2020/NĐ-CP\n"
    "1. Sửa đổi, bổ sung khoản 2 Điều 1 như sau:\n“2. Nội dung mới.”\n"
    "Điều 2. Hiệu lực thi hành\n1. Có hiệu lực từ ngày ký.\n"
)

def _store_docs(rag_dir, slug="fake_embed"):
    import ingest
    vs = ingest._load_or_create_faiss(rag_dir / slug, FakeEmbeddings())   # load_local khi đã có index
    return {d.metadata["chunk_id"]: d.metadata for d in vs.docstore._dict.values()}

def test_ingest_attaches_amendment_metadata_only_to_amending_khoan(tmp_path, monkeypatch):
    # ingest tmp_path / "10_2025_ND-CP_2.txt" với AMENDING_DOC (FakeEmbeddings, VECTOR_STORE_DIR=tmp_path/"rag", EMBED_MODEL=fake-embed)
    ...
    meta = _store_docs(tmp_path / "rag")
    assert meta["10_2025_ND-CP_2:1:1"]["sua_doi_van_ban"] == "9/2020/NĐ-CP"
    assert meta["10_2025_ND-CP_2:1:1"]["sua_doi"] == [{"dieu": "1", "khoan": "2", "diem": None, "loai": "sua_doi"}]
    assert "sua_doi" not in meta["10_2025_ND-CP_2:2:1"]
    assert "sua_doi_van_ban" not in meta["10_2025_ND-CP_2:2:1"]

def test_reingest_plain_doc_after_feature_skips_all(tmp_path, monkeypatch):
    # Review Focus 2: văn bản thường ingest hai lần -> lần 2 num_skipped == chunks, num_added == 0,
    # và metadata không có khóa sua_doi (hash giống hệt trước thay đổi).
    ...
```

(Phần `...` dựng giống `test_ingest_same_file_twice_is_idempotent`; nếu `_load_or_create_faiss` không đọc lại được docstore thì đọc qua `FAISS.load_local` như `servers/regulation.py`.)

- [ ] **Step 2: Chạy test, xác nhận thất bại**

Run: `.\.venv\Scripts\python -m pytest tests/test_ingest.py -q` → test metadata FAIL (KeyError `sua_doi_van_ban`).

- [ ] **Step 3: Sửa `ingest.py`**: `ingest_file` gọi `amendment_map(text)` (trên văn bản đọc từ file, cùng chuỗi đưa vào `split_dieu_khoan`) và truyền vào `_build_documents`; `_build_documents` chỉ thêm hai khóa khi `(chunk["dieu"], chunk["khoan"])` có trong map.

- [ ] **Step 4: Chạy test, xác nhận qua.** Full suite xanh.

- [ ] **Step 5: Ghi tiến độ.**

---

### Task 4: Tra ngược và ba trường mới trong `search_rules`

**Files:**
- Modify: `servers/regulation.py` (`_corpus`, `_search`; hàm mới `_build_links`, `_annotate`)
- Test: `tests/test_regulation_search.py`

**Interfaces:**
- Consumes: metadata `sua_doi`, `sua_doi_van_ban` (Task 3); `doc_number` (Task 1).
- Produces:
  - `_corpus(settings)` trả thêm khóa `"links"`: `{"amend": dict[(doc, dieu, khoan|None), list[dict]], "repeal": dict[(doc, dieu, khoan|None), list[str]]}`, dựng bởi `_build_links(docs: list[Document]) -> dict`.
  - Mỗi kết quả `search_rules`: `{source, van_ban, dieu, khoan, chunk_id, text, score, sua_doi, sua_doi_boi, bai_bo}`:
    - `sua_doi: list[Target]` — metadata của chính chunk, `[]` nếu không có.
    - `sua_doi_boi: list[{van_ban, dieu, khoan, chunk_ids, pham_vi, text}]` — một phần tử cho mỗi khoản văn bản sửa đổi (gom chunk con theo `(source, dieu, khoan)` của chunk sửa, `chunk_ids` theo thứ tự docstore), chỉ Target `sua_doi`/`bo_sung`; `text` = nối text các chunk con bằng `"\n"`, cắt ở `settings.rag_max_chunk_chars` ký tự.
    - `pham_vi`: `"cả Điều"` khi khớp qua khóa `(doc, dieu, None)`; ngược lại `"khoản <k>"`, thêm `" (điểm a, e)"` khi các Target khớp có điểm (liệt kê theo thứ tự xuất hiện, không trùng).
    - `bai_bo: str | None` — mỗi Target `bai_bo` khớp sinh một chuỗi `"bị bãi bỏ bởi <van_ban>, Điều <d>, Khoản <k>"`, có điểm thì đầu chuỗi là `"điểm <x> "`; nhiều chuỗi nối bằng `"; "`.
  - Khóa tra cho một kết quả: `(doc_number(van_ban), dieu, khoan)` và `(doc_number(van_ban), dieu, None)`; với `khoan == "0"` chỉ dùng khóa `None`. `doc_number` trả `None` → không tra.
  - `rag_top5` item thêm `amended: bool` (= `sua_doi_boi` khác rỗng hoặc `bai_bo` khác `None`).
  - Chú thích làm sau xếp hạng/ngưỡng/cắt `top_k`; không đổi thứ tự, số lượng, `NO_RESULT`.

- [ ] **Step 1: Viết test thất bại**

Sửa test tập khóa hiện có: `assert {"source", "van_ban", "dieu", "khoan", "chunk_id", "text", "score", "sua_doi", "sua_doi_boi", "bai_bo"} == set(results[0])`, và với `ND_TEST` (không số hiệu) `results[0]["sua_doi"] == [] and results[0]["sua_doi_boi"] == [] and results[0]["bai_bo"] is None` (Review Focus 5: `test_doc_without_number_gets_no_links` — có thể là test riêng dùng fixture `regulation`).

Fixture mới `amended` (cùng cách monkeypatch như fixture `regulation`), ingest **văn bản sửa đổi trước** rồi văn bản gốc (Review Focus 1):

```python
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
# files: tmp_path/"9_2020_ND-CP_1.txt" (BASE), tmp_path/"10_2025_ND-CP_2.txt" (AMENDING); ingest AMENDING trước.
```

Tests (dùng `reg.search_rules(query, top_k=5)`; lấy kết quả theo `chunk_id`):

```python
def test_amended_khoan_carries_amending_text(amended):
    hit = by_id(reg.search_rules("thời điểm lập hóa đơn cung cấp dịch vụ", top_k=5), "9_2020_ND-CP_1:1:2")
    assert hit["sua_doi_boi"] == [{"van_ban": "Nghị định 10/2025/NĐ-CP", "dieu": "1", "khoan": "1",
                                   "chunk_ids": ["10_2025_ND-CP_2:1:1"], "pham_vi": "khoản 2",
                                   "text": ANY_CONTAINING("thời điểm thu tiền")}]
    assert hit["bai_bo"] is None

def test_unaffected_khoan_has_no_links(amended):   # 9_2020_ND-CP_1:1:1 -> [] / None
def test_repealed_khoan_has_bai_bo(amended):        # 9_2020_ND-CP_1:2:1 -> bai_bo == "bị bãi bỏ bởi Nghị định 10/2025/NĐ-CP, Điều 2, Khoản 1"
def test_whole_dieu_amendment_matches_khoan_0(amended):  # 9_2020_ND-CP_1:3:0 -> pham_vi == "cả Điều"
def test_amending_chunk_exposes_sua_doi(amended):   # 10_2025_ND-CP_2:1:1 -> sua_doi == [{"dieu": "1", "khoan": "2", "diem": None, "loai": "sua_doi"}]
def test_links_work_when_amending_doc_ingested_first(amended):  # Review Focus 1 (fixture đã ingest ngược)
def test_annotation_keeps_order_count_and_logs_amended(amended):
    # kết quả sắp score giảm dần, len <= top_k; rag_top5 item có khóa "amended", True cho 9_2020_ND-CP_1:1:2
def test_sua_doi_boi_text_truncated_and_chunk_ids_complete(...):
    # Review Focus 3: RAG_MAX_CHUNK_CHARS=200, khoản sửa đổi dài chia >= 2 chunk con
    # -> len(text) <= 200, chunk_ids == mọi chunk_id con của khoản đó theo thứ tự
def test_khoan_both_amended_and_point_repealed(...):
    # Review Focus 4: "Sửa đổi, bổ sung điểm a khoản 1 Điều 2" + "Bãi bỏ điểm b khoản 1 Điều 2"
    # -> sua_doi_boi[0]["pham_vi"] == "khoản 1 (điểm a)", bai_bo == "điểm b bị bãi bỏ bởi Nghị định 10/2025/NĐ-CP, Điều 2, Khoản 1"
```

(`by_id` = helper chọn kết quả theo `chunk_id`, fail nếu không có — query trong mỗi test chọn sao cho `KeywordReranker` đưa chunk cần kiểm vượt ngưỡng 0,7. `ANY_CONTAINING` = so khớp chuỗi con, viết bằng `assert "thời điểm thu tiền" in hit[...]["text"]` nếu đơn giản hơn.)

- [ ] **Step 2: Chạy test, xác nhận thất bại**

Run: `.\.venv\Scripts\python -m pytest tests/test_regulation_search.py -q` → FAIL (thiếu khóa `sua_doi_boi`).

- [ ] **Step 3: Sửa `servers/regulation.py`**: `_build_links` gọi trong `_corpus` sau khi có `docs`, lưu vào dict corpus; `_annotate(hit, corpus, settings)` áp lên danh sách `kept` sau ngưỡng; log `rag_top5` thêm `amended`. `_warm_up` không đổi.

- [ ] **Step 4: Chạy test, xác nhận qua.** Full suite xanh.

- [ ] **Step 5: Ghi tiến độ.**

---

### Task 5: Kiểm chứng trên NĐ 123/70 thật + câu hỏi loại (c)

**Files:**
- Modify: `eval/regulation_questions.phase1.jsonl` (thêm 3 dòng)
- Modify: `.superpowers/sdd/2026-12-09-phase1-standalone-rag/progress.md`

**Interfaces:**
- Consumes: toàn bộ Task 1–4; index thật `data/rag/baai_bge_m3`; model bge-m3 + bge-reranker-v2-m3 đã cache, GPU.

- [ ] **Step 1: Ingest lại cả hai văn bản**

Run: `.\.venv\Scripts\python ingest.py data/regulations/70_2025_ND-CP_577816.docx` rồi `...123_2020_ND-CP_445980.docx`.
Expected: NĐ 70 `chunks: 181`, `num_added + num_updated` bằng số chunk có `sua_doi` (ghi lại số này), `num_deleted` bằng số đó; NĐ 123 `num_skipped: 324`, `num_added: 0`.

- [ ] **Step 2: Thêm 3 câu hỏi loại (c)** vào jsonl, cùng schema các dòng cũ cộng `"expected_amended": true`: một câu về thời điểm lập hóa đơn theo NĐ 123 Điều 9 khoản 4 (bị sửa nhiều điểm, điểm g bị bãi bỏ), một câu về xử lý hóa đơn điện tử có sai sót (Điều 19, sửa cả Điều), một câu về nội dung NĐ 123 Điều 51 (bị bãi bỏ cả Điều). Người làm đọc tên/nội dung các Điều này trong index để đặt câu hỏi tự nhiên; `id` q21–q23, `topic` bắt đầu `sua_doi_`.

- [ ] **Step 3: Chạy check_rag**

Run: `.\.venv\Scripts\python -m scripts.check_rag --questions eval/regulation_questions.phase1.jsonl --out data/rag_eval_phase1_amend.json --mode direct`
Expected: 20 câu cũ có cùng `status` và cùng danh sách `chunk_id` theo thứ tự như `data/rag_eval_phase1.json`; q01/q02 (Điều 9 NĐ 123) có `sua_doi_boi` trỏ `Nghị định 70/2025/NĐ-CP`, Điều 1, Khoản 6; với mỗi câu q21–q23, ít nhất một kết quả có `sua_doi_boi` khác rỗng hoặc `bai_bo` khác `None`; kết quả Điều 9 khoản 4 (nếu xuất hiện) có cả hai. Ghi số liệu so sánh bằng một đoạn Python ngắn đọc hai file JSONL.

- [ ] **Step 4: Ghi tiến độ** (counts ingest, bảng so sánh, câu nào chưa đạt) vào `progress.md`.

---

### Task 6: Cập nhật proposal (md + docx) và Phụ lục B

**Files:**
- Modify: `Proposal Trợ lý kế toán SMB bằng giọng nói + ảnh hóa đơn.md`
- Modify: `Proposal Trợ lý kế toán SMB bằng giọng nói + ảnh hóa đơn.docx` (python-docx tại chỗ, giữ style: `Code`, `CodeChar`, `Heading2/3`, bảng clone dòng)

**Interfaces:**
- Consumes: hợp đồng `search_rules` mới (Task 4), số liệu Task 5.

- [ ] **Step 1: Sửa `.md`** — bốn chỗ:
  1. Bảng A.3, dòng `regulation.search_rules`: cột trả về `[{van_ban, dieu, khoan, text, score, sua_doi, sua_doi_boi, bai_bo}]`.
  2. A.12, gạch đầu dòng "Văn bản sửa đổi …": thay bằng thiết kế mới — câu dẫn của văn bản sửa đổi được đọc khi nạp và lưu thành metadata `sua_doi` trên chunk của chính văn bản đó; `regulation-mcp` tra ngược khi nạp corpus và gắn `sua_doi_boi`/`bai_bo` vào kết quả; NĐ 123 không bị embed lại và thứ tự nạp không quan trọng.
  3. A.12, gạch đầu dòng `index(..., cleanup='incremental', …)`: đổi sang `cleanup='scoped_full'`, lý do: `incremental` dọn sau mỗi lô 100 document nên văn bản > 100 chunk bị embed lại mỗi lần nạp (đã sửa trong code ngày 11/12).
  4. `prompts/qa_agent.md` (A.10): thêm dòng "Đoạn có `sua_doi_boi` thì trích cả khoản sửa đổi và nói rõ đã được sửa; đoạn có `bai_bo` thì nói quy định đã bị bãi bỏ."
  Phụ lục B thêm hai dòng ngày `12/12/2026`: (a) liên kết sửa đổi NĐ 70 → NĐ 123 (A.3, A.10, A.12) — lý do: câu trả lời không dẫn khoản đã bị thay; bản nhẹ của R4; (b) `cleanup='scoped_full'` (A.12) — lý do như trên.

- [ ] **Step 2: Áp cùng nội dung vào `.docx`** bằng một script tạm trong scratchpad: tìm đoạn/ô bảng chứa câu cũ, thay text trong run giữ style; Phụ lục B thêm dòng bằng cách clone dòng cuối của bảng.

- [ ] **Step 3: Kiểm tra đồng bộ**

Run: script đọc cả hai file (docx qua python-docx: đoạn + ô bảng) và tìm chuỗi cũ: `cleanup='incremental'`, `` `[{van_ban, dieu, khoan, text, score}]` ``, `Khoản bị sửa được thêm metadata`.
Expected: không còn trong file nào; cả hai file có `scoped_full`, `bai_bo`, và hai dòng Phụ lục B ngày 12/12/2026.

- [ ] **Step 4: Ghi tiến độ**, đánh dấu plan xong.
