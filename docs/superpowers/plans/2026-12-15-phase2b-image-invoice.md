# Phase 2b (phần ảnh): đọc ảnh hóa đơn bằng VLM trên máy — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `extract_invoice` đọc ảnh JPEG/PNG và PDF scan bằng Qwen2-VL-2B chạy trên máy; hóa đơn từ ảnh luôn qua người duyệt.

**Architecture:** `sniff` nhận thêm `image`; `FileStore` nhận đuôi ảnh. Phần thuần `core/vlm_invoice.py` (prompt, đọc JSON của model, đổi ngày/tiền) tách khỏi phần nạp model `servers/vlm_reader.py`. `servers/invoice.py` gọi hàm in-process `extract_from_bytes(data, settings, reader)` để test được bằng reader giả. `gate` thêm lý do `source:image`.

**Tech Stack:** Python 3.11, transformers 5.27.0, accelerate, torch 2.6 cu124, pypdfium2, Pillow, FastMCP, LangGraph.

**Spec:** `docs/superpowers/specs/2026-12-15-phase2b-image-invoice-design.md`

## Global Constraints

- Lệnh chạy bằng `.\.venv\Scripts\python` trong `D:\ai_agent`; test async dùng `pytestmark = pytest.mark.asyncio`.
- Test không nạp torch/model, không gọi mạng; trừ test có `RUN_VLM_IT=1`.
- `core/` không import torch, transformers, MCP, LangGraph.
- `VLM_MODEL=Qwen/Qwen2-VL-2B-Instruct`, `VLM_DEVICE=cuda`, `max_pixels = 1280*28*28`, `do_sample=False`, `max_new_tokens = 600`; server đặt `USE_HUB_KERNELS=0`, `HF_HUB_OFFLINE=1`.
- Ảnh tối đa 40 triệu điểm ảnh; PDF scan chỉ trang 1, render 150 dpi.
- Không log, không đưa vào thông báo lỗi chuỗi model trả về (có MST, tên, số tiền); chỉ log độ dài và thời gian.
- `import servers.invoice` không được import `torch`/`transformers`: chỉ nạp khi có ảnh đầu tiên (XML/PDF lớp chữ không chậm đi).
- Mã lỗi mới: `VLM_UNAVAILABLE` (không thử lại). `Invoice.source` thêm `"image"`, `"pdf_scan"`.
- Hóa đơn `source in {"image", "pdf_scan"}` luôn `decision = "review"` với lý do `source:image`; luật `reject` vẫn thắng.
- XML và PDF có lớp chữ không đổi hành vi; VLM chỉ chạy khi `parse_pdf_text` trả `None` hoặc file là ảnh.
- Người dùng tự commit: bước Commit là gửi lệnh (kèm `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`). Không thêm `.env`, `data/`, `backups/`. Chỉ dùng hóa đơn giả (MST đầu 99); không dùng `C:\Users\nlhnh\Downloads\INV-pnb.pdf`.

## Review Focus

1. File đuôi `.jpg` nhưng nội dung là exe/zip: `sniff` trả `other` → `UNREADABLE`, không gọi VLM (Task 1).
2. Ảnh nhỏ về byte nhưng rất nhiều điểm ảnh (decompression bomb): `FILE_TOO_LARGE` trước khi decode đầy đủ (Task 1).
3. Model trả JSON trong ```json, có chú thích thừa, hoặc số dạng "2.289.000 đ" / "2,289,000": vẫn đọc đúng; JSON hỏng → `UNREADABLE` chứ không crash (Task 2).
4. Model "đoán" ngày dạng lạ ("26-11", "tháng 11/2026"): `invoice_date = None`, không bịa ngày (Task 2).
5. Hết VRAM/không có CUDA khi nạp model: `VLM_UNAVAILABLE` với hướng dẫn `RAG_DEVICE=cpu`, server vẫn sống cho XML/PDF (Task 3).

---

### Task 1: Nhận file ảnh

**Files:**
- Modify: `core/einvoice.py` (`sniff`), `core/file_store.py` (`ALLOWED_SUFFIXES`), `agent/session.py:23,68` (dùng lại `core.file_store.ALLOWED_SUFFIXES`; thông báo `check_upload` thành "Chỉ nhận file .xml, .pdf, .jpg, .jpeg hoặc .png."), `core/schemas.py` (`Invoice.source`)
- Create: `core/images.py`
- Test: `tests/test_einvoice.py`, `tests/test_file_store.py` (cạnh `test_supabase_save_read_roundtrip`, cùng client giả), `tests/test_images.py`, `tests/test_chat.py`

**Interfaces:**
- Produces: `sniff(data) -> Literal["xml", "pdf", "image", "other"]`; `ALLOWED_SUFFIXES = {".xml", ".pdf", ".jpg", ".jpeg", ".png"}`; `MAX_IMAGE_PIXELS = 40_000_000`; `load_image(data: bytes) -> PIL.Image.Image` (RGB) ném `DomainError("FILE_TOO_LARGE")` khi quá điểm ảnh (đọc kích thước bằng `Image.open` trước `.load()`), `DomainError("UNREADABLE")` khi ảnh hỏng.

- [ ] **Step 1: Viết test**: `test_sniff_image` (JPEG `b"\xff\xd8\xff..."`, PNG `b"\x89PNG\r\n\x1a\n..."` → `"image"`; `b"MZ\x90..."` → `"other"`); `test_local_store_accepts_images` (`.jpg`, `.png` lưu và đọc lại được); `test_supabase_store_accepts_images` (client giả như test supabase hiện có); `test_session_suffixes_follow_store` (`agent.session.ALLOWED_SUFFIXES is core.file_store.ALLOWED_SUFFIXES` hoặc bằng nhau); `test_check_upload_accepts_images` (`check_upload` nhận `.JPG`, từ chối `.gif` với thông báo mới); `test_load_image_rejects_pixel_bomb` (PNG 8000×6000 tạo bằng `Image.new("1", ...)` cho nhẹ → `FILE_TOO_LARGE`); `test_load_image_corrupt` (JPEG header + rác → `UNREADABLE`); `test_invoice_source_accepts_image` (`Invoice(source="pdf_scan")` hợp lệ).
- [ ] **Step 2:** `pytest tests/test_einvoice.py tests/test_file_store.py tests/test_images.py` → FAIL.
- [ ] **Step 3:** Code theo Interfaces.
- [ ] **Step 4:** Chạy lại cùng lệnh + `tests/test_chat.py` → PASS.
- [ ] **Step 5: Commit** `feat(core): accept JPEG/PNG invoices (sniff, FileStore, pixel limit)`.

### Task 2: Đọc kết quả VLM (thuần)

**Files:**
- Create: `core/vlm_invoice.py`
- Test: `tests/test_vlm_invoice.py`

**Interfaces:**
- Produces: `VLM_PROMPT: str` (nội dung theo spec 5.3, khóa JSON: `seller_name, seller_tax_id, buyer_name, buyer_tax_id, invoice_symbol, invoice_number, ngay_text, subtotal, vat_amount, total_amount, lines[description, quantity, unit_price, amount]`); `parse_vlm_output(text: str, source: Literal["image", "pdf_scan"]) -> Invoice`; `parse_ngay(text: str | None) -> str | None`.

- [ ] **Step 1: Viết test**:
  - `test_parse_plain_json` và `test_parse_fenced_json_with_chatter` (```json … ``` kèm câu dẫn) → các trường đúng, `source` đúng, `field_conf[f] == 1.0` với trường có giá trị và `0.0` với `None`.
  - `test_parse_ngay`: "Ngày 26 tháng 11 năm 2026" → "2026-11-26"; "26/11/2026" → "2026-11-26"; "2026-11-26" giữ; "26-11", "tháng 11/2026", "31/02/2026", `None` → `None`.
  - `test_money_and_tax_id`: "2.289.000 đ", "2,289,000", 2289000 → 2289000; MST "99 1661 3186" → "9916613186"; MST chi nhánh "0101234567 - 001" → "0101234567-001" (bỏ khoảng trắng, giữ gạch, như `_tax_id` trong `core/einvoice.py`); số hóa đơn giữ nguyên chuỗi.
  - `test_unreadable`: không có JSON; JSON hỏng; JSON thiếu cả `seller_tax_id`, `invoice_symbol`, `invoice_number`, `total_amount` → `DomainError("UNREADABLE")`. Thiếu chỉ `invoice_symbol` → vẫn trả `Invoice`.
  - `test_lines_capped_and_optional`: 25 dòng → 20; `lines` thiếu → `[]`.
  - `test_prompt_mentions_rules`: `VLM_PROMPT` chứa "ngay_text", "null", "không đoán".
- [ ] **Step 2:** `pytest tests/test_vlm_invoice.py` → FAIL.
- [ ] **Step 3:** Code. JSON lấy khối `{...}` ngoài cùng; tiền bỏ ký tự không phải số; `parse_ngay` gấp dấu bằng `core.periods.fold_text` rồi khớp "ngay d thang m nam yyyy" như `parse_pdf_text`, "dd/mm/yyyy", "yyyy-mm-dd"; ngày phải hợp lệ (`date(y, m, d)` không ném lỗi). `DomainError("UNREADABLE")` không chứa chuỗi model trả về.
- [ ] **Step 4:** Chạy lại → PASS.
- [ ] **Step 5: Commit** `feat(core): parse VLM invoice JSON (ngay_text, money, unreadable rule)`.

### Task 3: VLM trong `invoice-mcp`

**Files:**
- Create: `servers/vlm_reader.py`
- Modify: `servers/invoice.py`, `config.py` (`vlm_model`, `vlm_device`; bỏ `ocr_mode`), `agent/mcp_client.py` (`server_env("invoice")` truyền `VLM_MODEL`, `VLM_DEVICE`), `requirements.txt` (`transformers==5.27.0`, `accelerate==<bản trong venv>`); gỡ `bitsandbytes` khỏi venv
- Test: `tests/test_invoice_server.py`

**Interfaces:**
- Consumes: `sniff`, `load_image` (Task 1); `VLM_PROMPT`, `parse_vlm_output` (Task 2).
- Produces:
  - `class VlmReader: def __init__(self, settings); def read(self, image: Image.Image, prompt: str) -> str` — import `torch`/`transformers` và nạp model ở lần `read` đầu (`from_pretrained(..., local_files_only=True)`, không dựa riêng vào `HF_HUB_OFFLINE`); mọi lỗi nạp (không CUDA, model chưa tải, `torch.cuda.OutOfMemoryError`) → `DomainError("VLM_UNAVAILABLE", "... tải model bằng scripts.download_models; hết VRAM thì đặt RAG_DEVICE=cpu")`. Đặt `os.environ.setdefault("USE_HUB_KERNELS", "0")`, `os.environ.setdefault("HF_HUB_OFFLINE", "1")` trước khi import transformers.
  - `extract_from_bytes(data: bytes, settings, reader) -> dict` trong `servers/invoice.py`: thứ tự xml → pdf lớp chữ → pdf scan (render trang 1, 150 dpi, `pypdfium2`) → image; trả `{"invoice", "meta": {"source", "n_items"}}`. Tool `extract_invoice` dùng một `VlmReader` toàn cục.
- [ ] **Step 1: Viết test** (gọi `extract_from_bytes` trực tiếp, `FakeReader` trả chuỗi JSON cố định và đếm số lần gọi):
  - `test_import_does_not_load_torch`: subprocess `python -c "import servers.invoice, sys; print('torch' in sys.modules, 'transformers' in sys.modules)"` → `False False`.
  - `test_image_goes_to_vlm`: JPEG nhỏ → `source == "image"`, reader gọi 1 lần với ảnh RGB.
  - `test_scanned_pdf_renders_page_one`: PDF không lớp chữ (tạo bằng Pillow `save(format="PDF")`) → `source == "pdf_scan"`, reader gọi 1 lần.
  - `test_text_pdf_and_xml_never_call_vlm`: `tests/fixtures/einvoice/valid.pdf` và `valid.xml` → reader gọi 0 lần, kết quả như trước.
  - `test_vlm_unavailable_keeps_server_usable` (Review Focus 5): reader ném `DomainError("VLM_UNAVAILABLE")` → lỗi đó lan ra; gọi tiếp với XML vẫn thành công.
  - `test_fake_jpg_is_unreadable` (Review Focus 1): file `.jpg` nội dung `MZ...` → `UNREADABLE`, reader gọi 0 lần.
  - `test_server_env_passes_vlm_settings`: `server_env("invoice", s)` có `VLM_MODEL`, `VLM_DEVICE`.
- [ ] **Step 2:** `pytest tests/test_invoice_server.py` → FAIL.
- [ ] **Step 3:** Code; `VlmReader.read` theo cách của bước chạy thử (`AutoProcessor` với `min_pixels=256*28*28`, `max_pixels=1280*28*28`; `AutoModelForImageTextToText` bf16 `device_map=settings.vlm_device`; chat template một ảnh + prompt; cắt token đầu vào khi decode).
- [ ] **Step 4:** `pytest tests/test_invoice_server.py tests/test_einvoice.py` → PASS.
- [ ] **Step 5: Commit** `feat(invoice-mcp): read images and scanned PDFs with local Qwen2-VL-2B`.

### Task 4: Ảnh luôn qua người duyệt

**Files:**
- Modify: `agent/nodes.py` (`gate`, bảng thông báo lỗi của `_render`)
- Test: `tests/test_graph.py`

**Interfaces:**
- Consumes: `Invoice.source` (Task 1).
- Produces: lý do `"source:image"` trong `reasons`; thông báo `UNREADABLE` đổi thành "không đọc được file (nhận XML, PDF, ảnh JPEG/PNG)"; thêm `"VLM_UNAVAILABLE": "chưa đọc được ảnh vì model đọc ảnh chưa sẵn sàng trên máy"`.
- [ ] **Step 1: Viết test** (`FakeTools.extract_invoice` thêm nhánh: URI kết thúc `.jpg` trả hóa đơn từ `valid.xml` với `source="image"`, `field_conf` đủ 1.0):
  - `test_image_invoice_always_reviewed`: mọi luật đạt, tổng dưới `auto_limit_vnd` → dừng ở `human_review`, `reasons` chứa `"source:image"`; `add_entry` chưa gọi.
  - `test_same_invoice_from_xml_still_auto`: cùng nội dung `source="xml"` → không có `source:image` (giữ hành vi cũ).
  - `test_image_reject_rule_still_rejects`: `total_amount=None` → `rejected_rule`.
  - `test_vlm_unavailable_message`: `extract_invoice` ném `ToolFailure("VLM_UNAVAILABLE")` → reply chứa "model đọc ảnh".
- [ ] **Step 2:** `pytest tests/test_graph.py` → FAIL.
- [ ] **Step 3:** Code.
- [ ] **Step 4:** `pytest tests/test_graph.py tests/test_chat.py` → PASS.
- [ ] **Step 5: Commit** `feat(agent): invoices read from images always go to human review`.

### Task 5: `RAG_DEVICE`

**Files:**
- Modify: `config.py` (`rag_device: str = ""`, rỗng = để thư viện tự chọn như cũ), `ingest.py` (`build_embeddings(model_name, device: str = "")` → `model_kwargs={"device": device}` khi khác rỗng), `servers/regulation.py` (`build_reranker(model_name, device: str = "")` → `CrossEncoder(..., device=device)` khi khác rỗng), `agent/mcp_client.py` (`server_env("regulation")` truyền `RAG_DEVICE`)
- Test: `tests/test_regulation_search.py`
- Lưu ý: test hiện có monkeypatch `build_embeddings`/`build_reranker` bằng lambda một tham số; `regulation.py` chỉ truyền `device` khi `rag_device` khác rỗng để các test đó không phải sửa.

- [ ] **Step 1: Viết test** `test_rag_device_passed_to_models` (monkeypatch `regulation.build_embeddings`/`build_reranker` bằng hàm ghi lại kwargs; `rag_device="cpu"` → cả hai nhận `device="cpu"`; rỗng → không có kwarg `device`) và `test_server_env_passes_rag_device`.
- [ ] **Step 2:** Chạy → FAIL. **Step 3:** Code. **Step 4:** Chạy test regulation → PASS.
- [ ] **Step 5: Commit** `feat(regulation-mcp): RAG_DEVICE to free VRAM for the VLM`.

### Task 6: Tải model và test model thật

**Files:**
- Create: `scripts/download_models.py`, `tests/test_vlm_it.py`
- Modify: `.env.example` (thêm `VLM_MODEL`, `VLM_DEVICE`, `RAG_DEVICE`; bỏ `OCR_MODE`; chú thích cạnh `FILE_STORE`: "supabase = mọi chứng từ (XML, PDF, ảnh) lưu trên cloud; muốn giữ trên máy dùng local", và cạnh `RAG_DEVICE`: "đặt cpu nếu đọc ảnh báo VLM_UNAVAILABLE do hết VRAM" — repo chưa có README, chú thích này thay cho phần README của spec 5.1 đến Phase 5), `notebooks/asr_ocr_compare.md` (bảng kết quả chạy thử spec mục 3)

**Interfaces:**
- Produces: `python -m scripts.download_models` tải `settings.vlm_model` bằng `huggingface_hub.snapshot_download` (không tải gì khác).
- [ ] **Step 1: Viết `tests/test_vlm_it.py`** (bỏ qua trừ khi `RUN_VLM_IT=1`): sinh 10 hóa đơn bằng `scripts.gen_invoices.main(["--n", "10", "--out", str(tmp_path), "--seed", "7"])`, render JPEG nghiêng ±2°, mờ 0,6, quality 70 (như bước chạy thử); qua `extract_from_bytes` với `VlmReader` thật; ngưỡng: `seller_tax_id`, `invoice_symbol`, `invoice_number`, `subtotal`, `vat_amount`, `total_amount` mỗi trường ≥ 9/10, `invoice_date` ≥ 8/10, trung bình ≤ 20 s/ảnh từ ảnh thứ 2.
- [ ] **Step 2:** `pytest tests/test_vlm_it.py` không có cờ → SKIPPED. Với `RUN_VLM_IT=1` → ghi số đo.
- [ ] **Step 3:** Nếu ngày < 8/10: một vòng sửa `VLM_PROMPT` (Task 2 test vẫn xanh), chạy lại; vẫn chưa đạt → dừng, báo số đo cho người dùng (spec 6).
- [ ] **Step 4: Commit** `test(vlm): real-model check on 10 synthetic invoice photos; download script`.

### Task 7: Proposal

**Files:** `Proposal Trợ lý kế toán SMB bằng giọng nói + ảnh hóa đơn.md` và `.docx`.

- [ ] **Step 1:** Sao lưu vào `backups/2026-12-15/proposal_truoc_phase2b/`.
- [ ] **Step 2:** Sửa theo spec mục 7.4 (mục 6: VLM Qwen2-VL-2B trên máy, `transformers`, `accelerate`; mục 9: dòng 2b phần ảnh đã làm, giọng nói còn lại; A.3: `extract_invoice` nhận ảnh/PDF scan, lỗi `VLM_UNAVAILABLE`; ảnh luôn qua người duyệt; Supabase lưu mọi chứng từ) bằng cách của `.superpowers/sdd/2026-12-15-phase3b-free-sql/proposal_edit_3b.py` (chép script đó và `p3_helpers.py` sang workspace của plan này trước, vì workspace 3b có thể bị xóa); thêm dòng Phụ lục B 15/12/2026.
- [ ] **Step 3:** So đồng bộ md/docx bằng đếm từ khóa (`Qwen2-VL`, `VLM_UNAVAILABLE`, `source:image`, `pdf_scan`, `RAG_DEVICE`, `15/12/2026`) → 0 lệch.
- [ ] **Step 4: Commit** `docs(proposal): Phase 2b image invoices`.

### Task 8: Kiểm cuối

- [ ] **Step 1:** Toàn bộ suite → PASS (skip: Langfuse, VLM IT).
- [ ] **Step 2:** `RUN_VLM_IT=1 pytest tests/test_vlm_it.py` → đạt ngưỡng.
- [ ] **Step 3:** Thử tay `.\.venv\Scripts\python -m agent.chat --demo`, gõ `/file <ảnh.jpg>` (ảnh giả từ Task 6) và `/file <scan.pdf>` → dừng ở bước duyệt với lý do `source:image`; sửa trường sai bằng `/edit KEY=VALUE` nếu có; `/approve` → ghi sổ demo. Đo lần gọi đầu (nạp model ~20 s + đọc ~13 s): client MCP hiện không đặt timeout gọi tool (`agent/mcp_client.py`), nên không bị cắt; nếu bị cắt thì ghi ruling và đặt timeout rõ ràng.
- [ ] **Step 4:** Review cả nhánh bằng reviewer mới kèm Review Focus; sửa Critical/Important bằng TDD.
- [ ] **Step 5:** Gửi lệnh commit còn lại; hỏi trước khi gộp.
