# Đóng Phase 2a: chuyển căn cứ sang NĐ 254/TT 91, luật người mua, dọn nợ và merge

Ngày: 13/12/2026. Nhánh: `phase2a-ledger-flow`. Spec trước: `2026-12-12-phase2a-ledger-flow-design.md`.

## 1. Vì sao

Từ 01/7/2026, NĐ 254/2026/NĐ-CP thay toàn bộ NĐ 123/2020 và bãi bỏ NĐ 70/2025 (Điều 43 khoản 2). TT 91/2026/TT-BTC thay TT 32/2025 (Điều 25 khoản 2). Chỉ mục tìm quy định đã đổi sang NĐ 254 + TT 91 (bước đã làm ngày 13/12, `data/rag/`). Nhưng mấy thứ khác của Phase 2a vẫn còn theo văn bản cũ:

- Bộ câu hỏi đánh giá RAG (`eval/regulation_questions.phase1.jsonl`, 23 câu) hỏi theo NĐ 123/NĐ 70.
- Proposal dẫn NĐ 123/NĐ 70 ở khoảng 30 chỗ, kể cả căn cứ của luật `REQUIRED_FIELDS`.
- NĐ 254 có một quy định mà 8 luật hiện tại chưa xét. Phụ lục NĐ 254, mục 4, ghi: *"Hóa đơn không có thông tin người mua hoặc hóa đơn xuất cho người tiêu dùng thì không có giá trị để … hộ kinh doanh … sử dụng vào mục đích hạch toán chi phí"*. Sổ của hệ thống ghi đúng loại hóa đơn chi phí này.

Ngoài ra Phase 2a còn nợ: các lỗi nhỏ hoãn từ Task 1–5, review độc lập cho Task 6–8, và merge vào `master`.

## 2. Mục tiêu

1. Thêm luật thứ 9 `BUYER_INFO`. Hóa đơn thiếu thông tin người mua, hoặc ghi mã số của đơn vị khác, phải dừng chờ duyệt (người dùng đã chọn phương án "so MST cửa hàng").
2. Bộ đọc PDF đọc được tên và MST người mua. Script sinh hóa đơn có thêm ca lỗi người mua.
3. Có bộ câu hỏi đánh giá mới theo NĐ 254/TT 91, và `check_rag.py` in được tỉ lệ trúng.
4. Proposal (`.md` và `.docx`) dẫn đúng văn bản đang hiệu lực, có luật thứ 9 và cấu hình `SHOP_TAX_ID`, và ghi đủ các dòng Phụ lục B.
5. Xử lý hết các lỗi nhỏ đã hoãn.
6. Review toàn nhánh, sửa các lỗi review tìm ra, rồi merge vào `master`.

**Không làm:**
- Nhãn hiệu lực cho văn bản cũ (phương án (b) đã bỏ).
- Phase 2b (giọng nói, ảnh).
- Xác minh cấu trúc XML thật theo QĐ 1450 (chờ file thật từ người dùng).
- Gỡ cơ chế liên kết sửa đổi (`sua_doi`, `bai_bo`). Code này vẫn đúng với văn bản sửa đổi sau này; chỉ là corpus hiện tại không có văn bản sửa đổi nào.

**Phải tránh:**
- Mã số người mua hay MST cửa hàng lọt vào log chưa che, hoặc vào `CheckResult.detail`. `detail` có thể được hiển thị và ghi log, nên chỉ được mô tả lỗi, không chứa dãy số.
- Đổi thứ tự 8 luật cũ.

## 3. Luật `BUYER_INFO`

**Cấu hình.** Thêm `Settings.shop_tax_id: str = ""` (biến môi trường `SHOP_TAX_ID`): MST (10 hoặc 13 số) hoặc số định danh cá nhân (12 số) của cửa hàng. Giá trị này được truyền xuống `invoice-mcp` cùng các ngưỡng luật khác (`_THRESHOLD_KEYS` trong `agent/mcp_client.py`).

**Mã hợp lệ của người mua.** Dùng `^\d{10}(-\d{3})?$` hoặc `^\d{12}$` (Điều 10 khoản 1 điểm d NĐ 254 cho phép MST hoặc số định danh cá nhân). Khi so sánh, chỉ giữ lại chữ số, nên `0312345678-001` và `0312345678001` được coi là một.

**Thứ tự kiểm tra.** Dừng ở điều kiện đầu tiên đúng:

| Điều kiện | failed | detail (không chứa dãy số) |
|---|---|---|
| `buyer_tax_id` trống | có | `thieu ma so nguoi mua: khong du dieu kien hach toan chi phi (Phu luc ND 254, muc 4)` |
| sai định dạng | có | `ma so nguoi mua sai dinh dang` |
| `shop_tax_id` đã khai và khác (sau khi chỉ giữ chữ số) | có | `ma so nguoi mua khac SHOP_TAX_ID` |
| `shop_tax_id` trống | không | `chua khai SHOP_TAX_ID: chi kiem tra co/khong` |
| còn lại | không | không có |

- Severity là `review`. Gate giữ nguyên: luật nào failed thì chờ duyệt.
- Luật áp dụng cho **mọi** `doc_type`, kể cả `ban_le`. Đây là quyết định của tôi: theo NĐ 254, biên lai không ghi người mua cũng không được hạch toán chi phí. Người dùng vẫn duyệt để ghi sổ được.
- Luật được **thêm vào cuối** `CHECK_ORDER`. Các luật cũ giữ nguyên thứ tự.
- Sửa những chỗ đang đếm "8 luật": docstring của `core/accounting_rules.py`, ba test có `== 8` (`tests/test_accounting_rules.py`, `test_invoice_server.py`, `test_ledger_server.py`).

**Che log.** `observability._DIGIT_RE` hiện chỉ che dãy 10 hoặc 13 số. Thêm dãy 12 số để số định danh cá nhân cũng được che.

## 4. Bộ đọc PDF đọc người mua

`core/einvoice.py` hiện trả `buyer_name=None, buyer_tax_id=None` cho PDF. Cách sửa:

- Vùng người mua bắt đầu ở nhãn đầu tiên khớp "người mua", "đơn vị mua" hoặc "tên đơn vị" (so trên chữ đã bỏ dấu), nằm sau MST người bán.
- `buyer_tax_id` là giá trị của nhãn "mã số thuế"/"MST" đầu tiên trong vùng đó, chỉ lấy trên cùng dòng. Cách này giống cách đọc MST người bán sau lần sửa trước.
- `buyer_name` là giá trị trên cùng dòng của nhãn mở vùng.
- Phải đọc đúng cả fixture `tests/fixtures/einvoice/valid.pdf` (`Nguoi mua: …` / `MST: 0765432109`) lẫn PDF sinh ra ở cả 3 kiểu `PDF_STYLES`.
- Chữ "Người mua hàng" ở ô ký cuối trang không được làm hỏng kết quả: sau nó không có MST.

## 5. Script sinh hóa đơn

- Thêm hằng `SHOP_TAX_ID`, là MST giả có đầu "99". Mặc định mọi hóa đơn có người mua là cửa hàng này.
- Thêm hai lỗi vào `FAULTS`:
  - `missing_buyer_tax_id`: bỏ MST người mua (XML không có thẻ `MST` trong `NMua`, PDF không có dòng MST người mua).
  - `wrong_buyer_tax_id`: ghi một MST giả khác.
- Nhãn `expected_failed` được tính bằng `Settings(shop_tax_id=SHOP_TAX_ID)`. Test parser so `validate(parsed)` với nhãn, cùng `Settings` đó.
- Sau khi sửa, sinh lại `data/synth_invoices/` (200 hóa đơn, seed 0).

## 6. Bộ câu hỏi đánh giá

- File mới `eval/regulation_questions.nd254.jsonl`. File `phase1` giữ nguyên làm lịch sử.
- 23 câu: 20 câu trong phạm vi và 3 câu ngoài phạm vi (giữ q18–q20).
- Mỗi dòng gồm `id`, `question`, `expected_doc` (đúng chuỗi `van_ban` trong chỉ mục: `Nghị định 254/2026/NĐ-CP` hoặc `Thông tư 91/2026/TT-BTC`), `expected_dieu` (đúng chuỗi `dieu` trong chỉ mục, vd `"9"`, `"Phụ lục"`, `"Phụ lục I"`), `topic`, `out_of_scope`.
- Giữ các chủ đề cũ khi văn bản mới vẫn quy định. Thay 4 câu riêng về NĐ 70 (q14, q21–q23) bằng câu về: hiệu lực và chuyển tiếp (Điều 43, 44 NĐ 254; Điều 24 TT 91), việc bỏ thủ tục hủy hóa đơn, và thông tin người mua (Phụ lục NĐ 254 mục 4).
- Mỗi `expected_dieu` phải được đối chiếu với văn bản thật trước khi ghi vào file. Không được đoán.
- Câu hỏi không được nêu tên văn bản. Người dùng thật không biết số nghị định.

**Tỉ lệ trúng trong `scripts/check_rag.py`.** Cuối mỗi lần chạy, in một dòng tóm tắt:
- Câu trong phạm vi tính là trúng khi có ít nhất một kết quả khớp cả `expected_doc` và `expected_dieu`.
- Câu ngoài phạm vi tính là đúng khi `status == "no_result"`.
- Không thêm thư viện. Chỉ đếm trên các bản ghi đã có.

## 7. Proposal (`.md` và `.docx`)

Áp dụng quy tắc trong memory: sửa cả hai file bằng một danh sách thay đổi; sửa docx tại chỗ bằng python-docx, giữ style; kiểm đồng bộ bằng cách đếm chuỗi; sao lưu vào `backups/2026-12-13/`.

**Những chỗ cần sửa:**
- Bảng nguồn dữ liệu (mục 2): NĐ 254 + TT 91; NĐ 123/NĐ 70 ghi "hết hiệu lực 01/7/2026, không nạp".
- Mô tả RAG (mục 3), schema hóa đơn (căn cứ Điều 10 NĐ 254), bảng đánh giá (mục 6), baseline `R0_full_context`, loại câu hỏi (c) "có sửa đổi". Loại (c) ghi rõ corpus hiện không có văn bản sửa đổi.
- A.4: thêm dòng `BUYER_INFO`; đổi căn cứ của `REQUIRED_FIELDS`; "tám luật" thành "chín luật" (mục 9 và Phụ lục B 13/12 giữ nguyên vì là lịch sử).
- A.12 (nạp văn bản): thêm phụ lục văn xuôi, bỏ phụ lục biểu mẫu, lệnh `ingest.py --remove`.
- A.14: thêm `SHOP_TAX_ID`.
- Tài liệu tham khảo: thêm NĐ 254 và TT 91. Giữ NĐ 123/NĐ 70, ghi chú đã hết hiệu lực.
- Phụ lục B, ngày 13/12/2026, mỗi việc một dòng:
  - đổi văn bản;
  - chia phụ lục;
  - luật `BUYER_INFO` và `SHOP_TAX_ID`;
  - bộ đọc hai định dạng và sửa luật VAT;
  - script sinh hóa đơn;
  - bộ câu hỏi mới.

## 8. Lỗi nhỏ đã hoãn: quyết định

| Lỗi | Quyết định |
|---|---|
| `_code` không ai gọi (`core/accounting_rules.py:77`) | Xóa |
| `import pytest` thừa (`tests/test_accounting_rules.py`) | Xóa |
| `assert` thứ tự luật trong `validate` | Xóa. Test đã kiểm thứ tự, mà `assert` mất tác dụng khi chạy với `-O` |
| `file_store.save` không kiểm đuôi file | Chỉ nhận `.xml` và `.pdf`, ngoài ra raise `ValueError`. Đây là ranh giới tin cậy của server |
| Thiếu test gọi `update_entry` hai lần | Thêm test theo contract hiện tại: gọi lần hai cùng `idempotency_key` thì trả lại đúng kết quả lần đầu, version không tăng, không thêm dòng audit |
| `open_tools` không đặt cwd | Đặt `cwd=REPO`. `server_env` truyền đường dẫn tuyệt đối (`FILES_DIR`, `DATABASE_PATH`) để agent và server cùng trỏ một chỗ dù chạy CLI từ thư mục khác |
| `requirements.txt` chưa sắp xếp (Task 1) | Bỏ qua (chỉ thẩm mỹ) |
| PDF đọc ký hiệu thành chữ thường (Task 3) | Đã sửa ở Task 8 |

## 9. Review và merge

- Review độc lập toàn bộ `master..HEAD` bằng một reviewer mới (subagent), trọng tâm Task 6–8 và các commit ngày 13/12.
- Lỗi mức important được sửa và có test. Lỗi nhỏ thì sửa hoặc ghi lại lý do bỏ qua.
- Merge vào `master` chỉ khi toàn bộ test qua, và chỉ sau khi người dùng đồng ý.

## 10. Phần để người làm tự quyết

Tên hàm, regex nhãn người mua, cách sắp câu hỏi đánh giá, câu chữ tiếng Việt trong proposal. Tất cả phải tuân theo ràng buộc ở trên.
