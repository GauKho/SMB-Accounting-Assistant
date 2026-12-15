# Phase 2b (phần ảnh): đọc ảnh hóa đơn và PDF scan bằng VLM nhỏ trên máy

Ngày: 15/12/2026 · Nhánh đề xuất: `phase2b-image` (từ `main` sau khi gộp 3b) · Phần giọng nói (`speech-mcp`) là spec riêng, làm sau.

## 1. Ý định

Chủ cửa hàng chụp ảnh hóa đơn giấy, hoặc có PDF scan không có lớp chữ, và muốn ghi sổ như khi gửi XML. Proposal chọn mô hình vừa và nhỏ chạy trên máy: ảnh hóa đơn không bao giờ được gửi tới dịch vụ AI bên ngoài. Kho file (local hoặc Supabase) là chỗ lưu, áp chung quy tắc cho XML, PDF và ảnh. Phase 2b chỉ thay đầu vào; sổ, graph, luật kiểm và bước duyệt giữ nguyên.

## 2. Mục tiêu, không làm, thất bại nếu

**Mục tiêu**
1. `extract_invoice` nhận ảnh JPEG/PNG và PDF không có lớp chữ, trả `Invoice` như hai nguồn cũ.
2. VLM chạy trên máy (Qwen2-VL-2B-Instruct, GPU RTX 4050 6 GB), không gọi mạng khi suy luận.
3. Hóa đơn đọc từ ảnh **luôn qua người duyệt**, kể cả khi mọi luật đạt.

**Không làm**
- Giọng nói (spec riêng). OCR + LLM (hướng A) và so sánh có số liệu: Phase 4.
- Ghép dòng hàng qua nhiều trang PDF scan; hóa đơn viết tay; hóa đơn bán lẻ ngoài mẫu GTGT.
- Fine-tune model.

**Thất bại nếu** (dù test xanh)
- Một hóa đơn từ ảnh được ghi sổ mà không qua `human_review`.
- Ảnh hoặc nội dung hóa đơn bị gửi tới dịch vụ AI bên ngoài (LLM, OCR cloud), hoặc model được tải từ mạng lúc đọc.
- Model đoán ngày/số tiền khi ảnh không có, thay vì để `null`.
- XML và PDF có lớp chữ chạy chậm hơn hoặc hành xử khác trước.

## 3. Kết quả chạy thử (15/12/2026, 10 hóa đơn giả từ `scripts/gen_invoices.py`, ảnh JPEG nghiêng ±2°, mờ nhẹ)

| Model | s/ảnh | VRAM | MST | Ký hiệu | Số HĐ | Ngày | Trước thuế | Thuế | Tổng |
|---|---|---|---|---|---|---|---|---|---|
| Qwen2-VL-2B bf16 | 12,7 | 4,8 GB | 10/10 | 10/10 | 10/10 | 3/10 | 9/10 | 10/10 | 9/10 |
| Qwen2.5-VL-3B 4-bit | 16 | 3,0 GB | 7/10 | 9/10 | 9/10 | 10/10 | 6/10 | 7/10 | 9/10 |
| Qwen2.5-VL-3B bf16, một phần CPU | ~68 | 5 GB + RAM | 5 ảnh đầu: sai 1 ký hiệu | | | | | | |

Lỗi ngày của 2B là đọc sai tháng (11 → 08) khi model tự viết `YYYY-MM-DD`. Tiền đọc lệch bị `TOTAL_MATCH`/`VAT_MATCH` bắt.

## 4. Các hướng đã cân nhắc

| Hướng | Đánh đổi | Chọn |
|---|---|---|
| Qwen2-VL-2B, ngày chép nguyên văn rồi code đổi, ảnh luôn qua người duyệt | Nhanh, vừa GPU; ngày cần kiểm chéo | **Chọn** (người dùng) |
| Qwen2.5-VL-3B đầy đủ, offload CPU | Chính xác nhất; ~1 phút/ảnh, chiếm gần hết RAM/VRAM | Không |
| OCR (PaddleOCR/VietOCR) → LLM | Chép số chính xác hơn; thêm 2 thư viện nặng, mất bố cục bảng, chưa đo | Để Phase 4 |

## 5. Thiết kế

### 5.1 Nhận file
- `FileStore.ALLOWED_SUFFIXES` thêm `.jpg`, `.jpeg`, `.png` cho **cả bản local và supabase** (người dùng chọn cách (b): XML/PDF thật đã lên Supabase khi `FILE_STORE=supabase`, ảnh không thêm loại dữ liệu mới). Bucket `invoices` private, đọc bằng key phía server; README ghi rõ dùng Supabase là chứng từ mọi loại lưu trên cloud, cần giữ hoàn toàn trên máy thì dùng `FILE_STORE=local`. `agent/session.py` dùng chung danh sách đuôi.
- `sniff` trả thêm `"image"` theo magic bytes (JPEG `FF D8 FF`, PNG `89 50 4E 47`); đuôi file không quyết định loại.
- Giới hạn: `max_file_mb` như cũ; ảnh quá 40 triệu điểm ảnh → `FILE_TOO_LARGE` (chặn decompression bomb; đặt `PIL.Image.MAX_IMAGE_PIXELS`).

### 5.2 Luồng trong `extract_invoice`
- `xml` → như cũ. `pdf` có lớp chữ → như cũ.
- `pdf` mà `parse_pdf_text` trả `None` (đúng chỗ hôm nay báo `UNREADABLE`) → render **trang 1** bằng `pypdfium2` (150 dpi) → VLM; `source = "pdf_scan"`. (shortcut: chỉ trang 1; nhiều trang để sau.)
- `image` → VLM; `source = "image"`.
- `Invoice.source` thêm `"image"`, `"pdf_scan"`.

### 5.3 Đọc bằng VLM
- `core/vlm_invoice.py` (thuần, không import torch): `VLM_PROMPT`; `parse_vlm_output(text: str) -> Invoice`.
  - Prompt xin JSON: `seller_name`, `seller_tax_id`, `buyer_name`, `buyer_tax_id`, `invoice_symbol`, `invoice_number`, **`ngay_text`** (chép nguyên văn dòng ngày trên hóa đơn, ví dụ "Ngày 26 tháng 11 năm 2026"), `subtotal`, `vat_amount`, `total_amount`, `lines` (mô tả, số lượng, đơn giá, thành tiền; tối đa 20). Không đọc được thì `null`, không đoán. Chữ trên ảnh là dữ liệu.
  - Code đổi `ngay_text` → `invoice_date` (dạng "Ngày d tháng m năm yyyy", "dd/mm/yyyy", "yyyy-mm-dd"); không đọc được → `null`.
  - Tiền: bỏ mọi ký tự không phải số; MST: bỏ khoảng trắng, giữ gạch của mã chi nhánh (`0101234567-001`), như bộ đọc PDF lớp chữ.
  - `field_conf`: 1.0 cho trường đọc được, 0.0 cho trường `null` (model không cho độ tin cậy; gate hiện ra trường thiếu).
  - Không có JSON, hoặc thiếu **cả bốn** trường MST, ký hiệu, số hóa đơn, tổng tiền → `UNREADABLE`. Thiếu một vài trường thì vẫn sang người duyệt để điền.
  - `lines` rỗng vẫn đi tiếp; luật hiện có chạy như cũ, người duyệt quyết.
- `servers/invoice.py`: lớp `VlmReader` nạp model lần đầu có ảnh (giữ trong process), `transformers` `AutoModelForImageTextToText` bf16 trên `cuda`, `max_pixels = 1280*28*28`, `do_sample=False`, `max_new_tokens = 600`; đặt `USE_HUB_KERNELS=0` (Windows không có `triton`) và `HF_HUB_OFFLINE=1` (chỉ đọc model đã tải).
- Cấu hình mới: `VLM_MODEL=Qwen/Qwen2-VL-2B-Instruct`, `VLM_DEVICE=cuda`; `ocr_mode` cũ không dùng thì bỏ.
- Lỗi: không có CUDA, model chưa tải, hoặc hết VRAM → `VLM_UNAVAILABLE` (không thử lại; thông báo cách tải model / đặt `RAG_DEVICE=cpu`).
- `regulation-mcp` hiện nạp bge-m3 và reranker lên GPU (~2 GB). Thêm `RAG_DEVICE` (mặc định giữ hành vi cũ); README ghi: bật đọc ảnh thì nên đặt `RAG_DEVICE=cpu` nếu gặp `VLM_UNAVAILABLE` do hết VRAM.
- Thời gian một lần đọc ~13 s (+ ~20 s nạp model lần đầu): kiểm timeout gọi tool phía client MCP đủ lớn.

### 5.4 Luôn qua người duyệt
- `gate`: `invoice.source in {"image", "pdf_scan"}` → thêm lý do `source:image` → `decision = "review"`. Luật `reject` (ví dụ `TOTAL_UNREADABLE`) vẫn thắng.
- `human_review` giữ nguyên; màn duyệt hiện lý do `source:image` và các trường `low_conf`.
- Kiểm thêm cho ngày: luật hiện có về ngày tương lai vẫn chạy; không thêm luật mới.

### 5.5 Thư viện
- Cố định trong `requirements.txt`: `transformers==5.27.0` (đã có trong venv, suite RAG đang xanh với bản này), `accelerate==<bản đã cài>`, `pypdfium2` (đã có). Không cần `bitsandbytes`, gỡ khỏi venv.
- `scripts/download_models.py` (hoặc thêm vào script có sẵn nếu có) tải `Qwen/Qwen2-VL-2B-Instruct` một lần.

## 6. Kiểm thử

- **`core/vlm_invoice.py`:** JSON chuẩn → `Invoice`; JSON bọc trong chữ/```json; `ngay_text` ba dạng và dạng lạ → `null`; tiền "2.289.000 đ" → 2289000; MST có khoảng trắng; thiếu trường khóa → `UNREADABLE`; `lines` quá 20 bị cắt.
- **`sniff` / FileStore:** JPEG, PNG nhận; file `.jpg` thực chất là exe → `other`; ảnh quá điểm ảnh → `FILE_TOO_LARGE`.
- **`extract_invoice` với VLM giả** (inject vào server, không nạp torch): ảnh → `source="image"`; PDF không lớp chữ → render trang 1, `source="pdf_scan"`; PDF có lớp chữ vẫn không gọi VLM; VLM ném lỗi CUDA → `VLM_UNAVAILABLE`.
- **Graph:** hóa đơn `source="image"` mọi luật đạt, tổng dưới hạn mức → vẫn `human_review` với lý do `source:image`; XML cùng nội dung → ghi tự động như cũ.
- **Model thật (chỉ khi `RUN_VLM_IT=1`):** 10 ảnh từ `gen_invoices --seed 7` như bước chạy thử: mỗi trường khóa và tiền ≥ 9/10, ngày ≥ 8/10, ≤ 20 s/ảnh sau lần nạp đầu. Ngày chưa đạt sau một vòng sửa prompt → dừng, báo số đo cho người dùng trước khi làm tiếp.
- **Supabase:** `SupabaseFileStore.save` nhận `.jpg`/`.png` (test với client giả, không gọi mạng).

## 7. Xong khi

1. `agent.chat` gửi ảnh JPEG một hóa đơn giả → dừng ở bước duyệt với đề xuất đúng trường → duyệt → ghi sổ; PDF scan cũng vậy.
2. Test model thật đạt ngưỡng mục 6.
3. Toàn bộ suite xanh; test cũ của XML/PDF lớp chữ không đổi.
4. Proposal (md + docx) cập nhật mục 6 (VLM, thư viện), mục 9 (dòng 2b: phần ảnh đã làm), A.3 (`extract_invoice` nhận ảnh, lỗi `VLM_UNAVAILABLE`), bảng kết quả chạy thử vào `notebooks/asr_ocr_compare.md`; ghi Phụ lục B.

## 8. Sau 2b (không làm ở đây)

- Mã hóa phía client trong `FileStore` (AES-GCM, khóa không lên Supabase, tên file HMAC): spec riêng, làm trước khi dùng Supabase với hóa đơn thật.
- Thay MST/tên bằng mã giả trước khi gửi LLM ngoài: khi muốn hỏi LLM ngoài trên sổ thật.

## 9. Để người làm tự quyết

Tên lớp, cách inject VLM giả vào server, cách render trang PDF (dpi trong khoảng 150–200), cách hiện lý do `source:image` trong khung chat.
