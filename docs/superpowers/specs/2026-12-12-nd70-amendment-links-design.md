# Liên kết sửa đổi NĐ 70/2025 → NĐ 123/2020 trong regulation RAG — Design

Ngày: 2026-12-12 · Trạng thái: đã duyệt (A + (i)), đã đối chiếu với code và dữ liệu thật · Phase: bổ sung cho Phase 1 (standalone RAG)

## 1. Mục đích và lý do

NĐ 70/2025/NĐ-CP sửa đổi, bổ sung và bãi bỏ nhiều Điều/Khoản của NĐ 123/2020/NĐ-CP. Hiện `search_rules` trả khoản NĐ 123 như thể còn nguyên hiệu lực, và khoản NĐ 70 chỉ được trích là "NĐ 70, Điều 1, Khoản 8" mà không biết nó sửa Điều nào của NĐ 123. Câu trả lời quy định có thể dẫn văn bản đã bị thay.

Theo khung Modular RAG (Gao et al., ACM TOIS 2026): thêm *metadata attachment* ở module Indexing và *mở rộng kết quả theo liên kết tri thức* ở module Post-retrieval. Đây là bản nhẹ của `R4_graphrag` (mục 7.2 proposal), phục vụ loại câu hỏi (c) "có sửa đổi" của E1.

## 2. Mục tiêu / không làm / thất bại nếu

**Mục tiêu**
- Khi ingest, mỗi chunk thuộc văn bản sửa đổi mang danh sách Điều/Khoản/điểm mà nó sửa, bổ sung hoặc bãi bỏ.
- Khi `search_rules` trả một khoản NĐ 123 đã bị sửa hoặc bãi bỏ, kết quả mang theo thông tin đó và nội dung khoản sửa đổi.
- Đọc câu dẫn tự động (regex), không nhập tay; kiểm bằng test trên đủ 44 câu dẫn thật của NĐ 70.

**Không làm**
- Không xử lý câu thay cụm từ toàn văn bản (NĐ 70 Điều 2 khoản 3).
- Không xử lý hiệu lực theo thời gian (ngày 01/06/2025), không hỏi "trước ngày X áp dụng bản nào".
- Không sửa nội dung chunk NĐ 123, không gộp/thay văn bản (cách iii đã loại).
- Không thêm kết quả riêng ngoài `top_k` (cách ii đã loại).
- Không làm GraphRAG.

**Thất bại nếu (dù chạy được)**
- Gắn nhầm: một khoản NĐ 123 không bị sửa lại bị gắn `sua_doi_boi` (ví dụ do đọc nhầm "vào sau khoản 2" thành sửa khoản 2). Gắn nhầm tệ hơn bỏ sót.
- Số kết quả, thứ tự rerank, ngưỡng và `NO_RESULT` thay đổi so với hiện tại.

## 3. Ràng buộc

- Giữ cấu trúc hiện có: `core/` thuần, tất định; side effect ở `ingest.py` và `servers/regulation.py`.
- `regulation-mcp` chỉ đọc; liên kết dựng lại khi `corpus_version` đổi, cùng lúc nạp FAISS/BM25.
- Test không tải model (embedding/reranker giả như `tests/test_regulation_search.py`).
- `data/` không vào repo, nên test dùng chuỗi câu dẫn chép vào test, không đọc file docx.
- Đổi metadata làm đổi hash chunk: lần ingest NĐ 70 sau thay đổi này sẽ embed lại 181 chunk (một lần, chấp nhận).
- Hợp đồng tool đổi, nên sửa proposal cả `.md` và `.docx` (bảng A.3, mục 4.1) và ghi một dòng Phụ lục B.

## 4. Các cách đã cân nhắc

| Cách | Mô tả | Đánh đổi | Kết luận |
|---|---|---|---|
| **A. Regex câu dẫn + tra ngược** | Ingest đọc câu dẫn khoản NĐ 70 → metadata; server dựng bảng (Điều, khoản) NĐ 123 → chunk NĐ 70 | Không nhập tay, dùng lại cho văn bản sửa đổi sau; regex phải đúng nhiều dạng câu | **Chọn** |
| B. Bảng JSON nhập tay | ~44 dòng ánh xạ | Chính xác với NĐ 70, nhưng mỗi văn bản mới phải nhập lại, dễ lệch khi đổi cách chia chunk | Loại |
| C. GraphRAG (R4) | LightRAG / graph Điều–Khoản | Nặng, ngoài nhu cầu | Loại |

Cách trả kết quả (người dùng chọn): **(i) giữ kết quả, thêm trường**. Loại (ii) thêm kết quả riêng (vượt `top_k`) và (iii) thay chunk (mất văn bản gốc).

## 5. Thiết kế

### 5.1 Đọc câu dẫn: `core/amendments.py` (thuần)

Áp dụng cho Điều có tiêu đề nhắc văn bản đích dạng `Nghị định số <số>/<năm>/NĐ-CP` (NĐ 70: Điều 1 "Sửa đổi, bổ sung một số điều của Nghị định số 123/2020/NĐ-CP…", Điều 2 "…kèm theo Nghị định số 123/2020/NĐ-CP"). Điều không nhắc văn bản đích (NĐ 70 Điều 3) không sinh liên kết.

Câu dẫn = dòng đầu của khoản, tới "như sau:" hoặc hết câu.

Hàm: `parse_amendment(heading: str) -> list[Target]`, với `Target = {dieu: str, khoan: str | None, diem: str | None, loai: "sua_doi" | "bo_sung" | "bai_bo"}`.
- `khoan=None` nghĩa là cả Điều.
- Một Target cho mỗi (khoản, điểm): "điểm a, điểm e khoản 4" → hai Target `k4/a`, `k4/e`. Khi tra ngược, mọi điểm của một khoản đều quy về khoản đó (chunk NĐ 123 chia theo khoản; `pham_vi` liệt kê các điểm).
- Câu không khớp dạng nào (ví dụ "Bổ sung Mẫu số …", "Thay thế cụm từ …") trả `[]`.

Quy tắc:
1. Bỏ cụm mốc vị trí `vào sau (khoản|Điều) <n>` trước khi tách, vì nó chỉ chỗ chèn chứ không phải chỗ bị sửa ("Bổ sung khoản 2a vào sau khoản 2 Điều 60" → chỉ khoản 2a; "Bổ sung Điều 34a và Điều 34b vào sau Điều 34" → Điều 34a, 34b).
2. Một câu dẫn trong NĐ 70 Điều 1 nhắm đúng một Điều đích; Điều đích là cụm `Điều <n>` cuối câu.
3. Khoản: mọi `khoản <n>` (n có thể có hậu tố chữ: `2a`). `điểm <x> khoản <n>` hoặc `điểm <x> vào khoản <n>` → Target cấp khoản `n` kèm `diem=x`. Nhiều điểm trước một khoản ("điểm a, điểm e, điểm l khoản 4") đều thuộc khoản đó.
4. Không có `khoản` nào → cả Điều (`khoan=None`), kể cả "Sửa đổi tên Điều 11 và sửa đổi, bổ sung Điều 11".
5. `loai`: phần câu bắt đầu "Bổ sung" → `bo_sung`; "Sửa đổi" → `sua_doi`; "Bãi bỏ" → `bai_bo`. Câu trộn ("Bổ sung điểm c, điểm d vào khoản 2; sửa đổi, bổ sung khoản 5…") gán theo động từ gần nhất phía trước.
6. Câu bãi bỏ (NĐ 70 Điều 2 khoản 4): tách theo `;`, mỗi đoạn có Điều riêng ("khoản 10 Điều 3; điểm g khoản 4 Điều 9; …; Điều 37; …; khoản 3, khoản 4 Điều 52").

Kết quả mong đợi cho đủ 44 câu dẫn được viết thành bảng trong test (nguồn chân lý của regex). Ví dụ:

| Câu dẫn (rút gọn) | Targets |
|---|---|
| Bổ sung điểm e vào khoản 1 Điều 2 | Đ2 k1 điểm e (bo_sung) |
| Sửa đổi, bổ sung khoản 1, khoản 2, điểm a, điểm e … khoản 4 Điều 9 và bổ sung điểm p, q, r vào khoản 4 Điều 9 | Đ9 k1, k2, k4 (các điểm a,e,l,m,n sửa; p,q,r bổ sung) |
| Sửa đổi, bổ sung khoản 1, bổ sung khoản 1a vào sau khoản 1, sửa đổi, bổ sung khoản 2 và khoản 4 Điều 15 | Đ15 k1, k1a, k2, k4 |
| Sửa đổi tên Điều 19 và sửa đổi, bổ sung Điều 19 | Đ19 cả Điều |
| Bổ sung Điều 22a vào sau Điều 22 | Đ22a cả Điều (bo_sung) |
| Bãi bỏ khoản 10 Điều 3; …; Điều 37; … | Đ3 k10, Đ9 k4 điểm g, Đ33 k2, Đ37, Đ50 k2, Đ51, Đ52 k3, k4, Đ53 k5 (bai_bo) |

### 5.2 Ingest

- Câu dẫn đọc từ **văn bản gốc đã chuẩn hóa**, không từ text của chunk (text chunk đã có tiền tố "…, Điều X, Khoản Y:", đã gộp khoảng trắng, và khoản 1 còn chứa câu dẫn của Điều). `core/amendments.py` có hàm `amendment_map(text) -> dict[(dieu, khoan), (van_ban_dich, list[Target])]`, tách Điều/khoản bằng chính `_DIEU_RE` và `_sequential_khoan_matches` của `core/rag.py` (và cùng điểm cắt `PHỤ LỤC`) để khóa (Điều, khoản) khớp với chunk; câu dẫn = dòng đầu tiên sau dấu mốc khoản.
- `ingest.py`: sau `split_dieu_khoan`, gọi `amendment_map(text)` rồi gắn **cùng** metadata cho mọi chunk có (dieu, khoan) tương ứng (mọi chunk con của một khoản):
  - `sua_doi_van_ban`: số văn bản đích, ví dụ `"123/2020/NĐ-CP"`;
  - `sua_doi`: list Target.
- Chunk không có Target (mọi chunk NĐ 123, NĐ 70 Điều 3, Điều 2 khoản 1–3) **không thêm hai khóa này**: thêm khóa rỗng làm đổi hash và buộc embed lại cả NĐ 123. Server đọc bằng `.get()` với mặc định `None`/`[]`. Vì vậy chỉ các chunk có Target được embed lại.
- Chia chunk và `chunk_id` không đổi.

### 5.3 Tra ngược và mở rộng kết quả: `servers/regulation.py`

Khi nạp corpus (cùng chỗ dựng BM25): dựng bảng `(số văn bản đích, dieu, khoan) → list chunk sửa`, và `(số văn bản đích, dieu, None)` cho sửa cả Điều. Số văn bản của một chunk lấy từ `van_ban` (ví dụ "Nghị định 123/2020/NĐ-CP" → "123/2020/NĐ-CP").

Sau rerank, ngưỡng và cắt `top_k` (không đổi), với mỗi kết quả giữ lại:
- Tra `(văn bản, dieu, khoan)` và `(văn bản, dieu, None)`.
- `sua_doi_boi`: list, mỗi phần tử là một khoản sửa đổi (gom các chunk con của khoản đó):
  `{van_ban, dieu, khoan, chunk_ids, pham_vi, text}`, trong đó `pham_vi` mô tả phạm vi ("khoản 4, điểm a, e" / "cả Điều") và `text` là nội dung các chunk con nối lại, cắt ở `rag_max_chunk_chars` ký tự.
- `bai_bo`: trích dẫn câu bãi bỏ (ví dụ `"Nghị định 70/2025/NĐ-CP, Điều 2, Khoản 4"`) nếu khoản (hoặc cả Điều, hoặc một điểm của khoản) bị bãi bỏ, ngược lại `None`. Bãi bỏ một điểm thì ghi rõ điểm trong chuỗi.
- `sua_doi`: Target của chính chunk (cho kết quả là chunk NĐ 70, để agent biết nó sửa Điều nào của NĐ 123); `[]` với chunk thường.

Trường hợp biên (quyết định của người viết spec):
- Bãi bỏ hoặc sửa một **điểm** gắn vào mọi chunk con của khoản đó (không dùng hậu tố `chunk_id` để khoanh điểm, vì hậu tố cũng dùng cho chia theo câu); chuỗi `bai_bo`/`pham_vi` ghi rõ điểm, ví dụ `"điểm g bị bãi bỏ bởi Nghị định 70/2025/NĐ-CP, Điều 2, Khoản 4"`.
- Chỉ "sửa đổi tên Điều X" kèm sửa vài khoản: chỉ liên kết các khoản đó (tên Điều không có chunk riêng).
- Chunk NĐ 123 "Khoản 0" (Điều không chia khoản) chỉ khớp liên kết cả Điều.
- Không tìm được số văn bản trong `van_ban` (tên file không theo mẫu số hiệu) → không có liên kết, không lỗi.

Kết quả luôn có đủ ba trường mới (rỗng/None khi không có). Log `rag_top5` thêm cờ `amended` (bool) cho mỗi item.

Hợp đồng `search_rules` mới: `[{source, van_ban, dieu, khoan, chunk_id, text, score, sua_doi, sua_doi_boi, bai_bo}]`.

### 5.4 Test

- `tests/test_amendments.py`: bảng đủ 44 câu dẫn thật → Targets mong đợi; các ca dễ sai ở 5.1 (mốc "vào sau", câu trộn, khoản `2a`, điểm, cả Điều, Điều `22a`, câu bãi bỏ nhiều đoạn, câu Mẫu/thay cụm từ → `[]`).
- `tests/test_ingest.py`: fixture văn bản đích nhỏ + văn bản sửa đổi nhỏ → metadata gắn đúng cho mọi chunk con; văn bản thường có `sua_doi=[]`.
- `tests/test_regulation_search.py`: hit trên khoản bị sửa có `sua_doi_boi` đúng; khoản bị bãi bỏ có `bai_bo`; khoản không bị sửa có `[]`/`None`; số kết quả và thứ tự như trước; cập nhật test so khớp tập khóa.

### 5.5 Kiểm chứng trên dữ liệu thật (ghi vào progress)

- Ingest lại NĐ 70: 181 chunk; `num_updated`/`num_added` chỉ bằng số chunk có `sua_doi`. Ingest lại NĐ 123: mọi chunk `num_skipped`.
- `check_rag` 20 câu: kết quả top không đổi so với trước; q01/q02 (Điều 9 NĐ 123, bị NĐ 70 Điều 1 khoản 6 sửa khoản 1, 2, 4) có `sua_doi_boi`.
- Thêm 2–3 câu loại (c) vào `eval/regulation_questions.phase1.jsonl`, ví dụ về khoản đã bị bãi bỏ (Điều 51) và Điều sửa cả Điều (Điều 19).

## 6. Để người làm tự quyết

- Tên hàm/kiểu dữ liệu nội bộ (TypedDict hay dataclass), miễn metadata lưu được trong FAISS docstore (dict/list thuần).
- Cách nhận diện văn bản đích trong tiêu đề Điều, miễn đúng với NĐ 70 và không gắn gì cho NĐ 123.
- Cập nhật `scripts/check_rag.py` nếu nó lọc mất trường mới khi ghi kết quả.
