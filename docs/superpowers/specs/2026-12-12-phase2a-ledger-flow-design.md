# Phase 2a: Luồng ghi sổ từ hóa đơn điện tử (XML/PDF): Design

Ngày: 2026-12-12 · Trạng thái: đã duyệt · Phase: 2a (tách từ Phase 2 của proposal, mục 9)

## 1. Mục đích và lý do

Phase 2 của proposal dựng luồng ghi sổ: nhận hóa đơn, trích xuất, kiểm tra, quyết định tự ghi hay dừng chờ người dùng duyệt, rồi ghi sổ. Đây là phần quyết định anti-goal quan trọng nhất của đề tài: **agent ghi số tiền sai vào sổ mà không hỏi lại**.

Người dùng (chủ cửa hàng SMB) đưa vào cả hóa đơn điện tử lẫn ảnh biên lai, **ưu tiên hóa đơn điện tử**. Hóa đơn GTGT hiện nay gần như toàn bộ là hóa đơn điện tử theo NĐ 123/2020: bản gốc là file XML, PDF chỉ là bản thể hiện. Đọc XML cho dữ liệu đúng tuyệt đối, không cần OCR.

Vì vậy Phase 2 được tách làm hai:
- **2a (spec này):** toàn bộ luồng ghi sổ với đầu vào là file XML/PDF có lớp chữ và lệnh **gõ chữ**.
- **2b (sau):** `speech-mcp` (giọng nói) và đọc ảnh/PDF scan bằng VLM. Hai phần này chờ kết quả đo WER/OCR của Phase 1 (dữ liệu chưa tải), và chỉ thay đầu vào, không đụng tới sổ hay graph.

Người dùng đã chọn cách tách này (cách A) thay vì làm trọn Phase 2 một lần (bị chặn bởi dữ liệu ASR/OCR) hay chỉ làm sổ với hóa đơn JSON tự viết (không thử đầu vào thật).

## 2. Mục tiêu / không làm / thất bại nếu

**Mục tiêu (điều kiện "xong", theo mục 9 proposal)**
1. Từ CLI, đưa vào một file XML hóa đơn điện tử hợp lệ cùng lệnh "ghi hóa đơn này" → sổ có đúng một bút toán, đúng số tiền, đúng danh mục.
2. Ca nghi ngờ (luật kiểm tra lệch, độ tin cậy thấp, vượt hạn mức) dừng ở bước duyệt; chạy tiếp được sau **approve**, **edit** (sửa trường rồi kiểm tra lại) và **reject**, kể cả khi lệnh tiếp tục là một lần chạy CLI khác.
3. Ghi lại cùng một hóa đơn không tạo bút toán thứ hai (cả khi gọi lại trong cùng lượt lẫn khi gửi lại ở lượt khác).
4. Lệnh sửa bản ghi ("đổi danh mục hóa đơn X sang vận chuyển") tìm đúng một bản ghi, dừng chờ duyệt, rồi sửa có kiểm tra phiên bản.
5. PDF hóa đơn điện tử có lớp chữ đọc được bảng hàng hóa; đọc sai thì luật tổng tiền bắt được và chuyển sang duyệt.
6. Mỗi tool có contract test theo bảng A.3 (đầu vào, đầu ra, mã lỗi).

**Không làm (2a)**
- Giọng nói (`speech-mcp`, node `transcribe`): 2b.
- Ảnh chụp, PDF scan, VLM: 2b. File không phải XML hay PDF có lớp chữ → trả `UNREADABLE`.
- Trả lời câu hỏi (`qa_agent`, `query_summary`), nhánh SQL tự do (`gen_sql`, `run_report`), Langfuse: Phase 3. Graph vẫn nhận các intent này nhưng trả lời bằng template "chưa hỗ trợ".
- FastAPI, Streamlit: Phase 5. Supabase `FileStore`: để sau (chỉ bản local).
- Kiểm chữ ký số của XML hóa đơn điện tử (proposal A.11 đã ghi "chưa kiểm trong MVP").
- Nhiều người dùng, phân quyền, nhiều cửa hàng.

**Thất bại nếu (dù chạy được)**
- Có bút toán được ghi mà không qua `gate`, hoặc được ghi tự động khi có luật kiểm tra lệch hay trường có độ tin cậy dưới ngưỡng (`silent_wrong_write` > 0).
- Cùng một hóa đơn (cùng MST người bán, ký hiệu, số hóa đơn) xuất hiện hai lần trong sổ.
- Resume sau khi dừng chờ duyệt làm chạy lại side effect (ghi hai lần, hoặc ghi trước khi người dùng trả lời).
- Nội dung trong file hóa đơn (tên hàng, ghi chú) điều khiển được hành vi agent (prompt injection, mục 4.3).

## 3. Ràng buộc

- Windows, Python 3.11 venv, không Docker; MCP chạy stdio, server chạy dạng module `python -m servers.<tên>` (mục 6, A.3).
- Giữ cấu trúc repo hiện có: `core/` thuần (không I/O mạng, không MCP); side effect ở `servers/` và `agent/`. Server báo lỗi nghiệp vụ bằng `DomainError` trong `core/`, `tool_log` đổi thành `ToolError` (đã có trong `logs.py`, 9.2).
- `config.py` là nơi duy nhất đọc `.env`; LLM gọi qua endpoint chuẩn OpenAI trong `.env` (`OPENAI_BASE_URL/API_KEY/MODEL`, hiện là `nemotron-3.5-super-vl-free`, đã qua `check_llm.py`). Mỗi MCP server chỉ nhận biến môi trường của nó (`SERVER_ENV`, A.3, mục 4.3).
- Ba file SQLite, mỗi file một tiến trình ghi (A.14): `data/ledger.db` chỉ `ledger-mcp` ghi; `data/checkpoints.db` chỉ agent ghi. `data/` không vào git.
- Tiền là số nguyên đồng (`INTEGER`), không dùng float cho tiền.
- Test không gọi LLM thật và không tải model: dùng model giả cho các node LLM. Test e2e chạy MCP server thật qua stdio (như `tests/test_mcp_smoke.py`).
- Endpoint LLM hiện là bản free, có thể lưu dữ liệu: chỉ dùng hóa đơn **giả** khi chạy với LLM thật.
- Dependency mới phải khóa phiên bản trong `requirements.txt`: `pdfplumber`, `defusedxml` (chưa cài).
- Mọi thay đổi so với proposal ghi vào Phụ lục B, sửa cả `.md` lẫn `.docx` của proposal.

## 4. Các cách đã cân nhắc

| Cách | Mô tả | Đánh đổi | Kết luận |
|---|---|---|---|
| **A. XML/PDF trước, giọng nói và ảnh sau** | Làm trọn luồng ghi sổ với file hóa đơn điện tử và lệnh gõ chữ; `speech-mcp` và VLM thành 2b | Đạt đủ ba điều kiện "xong" của Phase 2 ngay; demo "giọng nói + ảnh" lùi sang 2b | **Chọn** (người dùng duyệt) |
| B. Làm cả Phase 2 như proposal | Ba server cùng lúc, gồm PhoWhisper và VLM | Bị chặn tới khi có dữ liệu ASR/OCR và chốt phương án đọc ảnh; khối lượng khoảng gấp đôi | Loại |
| C. Chỉ sổ + graph, hóa đơn từ JSON tự viết | Bỏ `invoice-mcp` | Nhỏ nhất nhưng không thử đầu vào thật, trong khi đọc XML khá rẻ | Loại |

## 5. Thiết kế

Thiết kế chi tiết đã có trong proposal (A.1 graph, A.2 gate, A.3 hợp đồng tool, A.4 luật, A.5 ghi sổ, A.11 đọc XML/PDF, A.13 log, A.14 cấu hình/SQLite/FileStore). Mục này chốt phạm vi 2a và những chỗ khác proposal; phần không nhắc tới thì làm theo proposal.

### 5.1 Thành phần và vị trí

| Thành phần | File | Ghi chú |
|---|---|---|
| Schema | `core/schemas.py` (mở rộng) | Xem 5.2 |
| Luật kiểm tra | `core/accounting_rules.py` | Thuần; 8 luật A.4 + `patch_allowed`; dùng chung cho `invoice-mcp` và `ledger-mcp` |
| Đọc hóa đơn | `core/einvoice.py` | Thuần trên bytes: `sniff`, `parse_einvoice_xml`, `parse_pdf_text` |
| SQLite | `core/db.py`, `db/schema.sql` | `connect`, `ensure_schema`, lớp `Ledger` (truy vấn có tham số) |
| Lưu file | `core/file_store.py` | Chỉ `LocalFileStore`; tên file = sha256 + đuôi; URI `local:<sha>.<ext>` |
| `invoice-mcp` | `servers/invoice.py` | `extract_invoice(file_uri)`, `validate_invoice(invoice)` |
| `ledger-mcp` | `servers/ledger.py` | `add_entry`, `update_entry`, `list_entries`; resource/tool đọc danh mục |
| Graph | `agent/graph.py`, `agent/state.py`, `agent/nodes.py` | StateGraph A.1 rút gọn (5.5) |
| Prompt | `agent/prompts/parse_intent.md`, `agent/prompts/classify.md` | Theo A.10; nội dung file là dữ liệu tĩnh |
| Kết nối MCP | `agent/mcp_client.py` (mở rộng) | `open_mcp()` mở phiên giữ suốt lượt chạy, `SERVER_ENV` theo server (A.3) |
| CLI | `agent/cli.py` | `python -m agent.cli ...` (5.7) |

### 5.2 Schema hóa đơn

Giữ tên trường tiếng Anh đang có trong `core/schemas.py` (đã có test), không đổi sang tên tiếng Việt của pseudo code proposal. **Thêm:**
- `invoice_symbol: str | None`: ký hiệu hóa đơn (`KHHDon`). Cần cho khóa chống trùng.
- `doc_type: Literal['gtgt', 'ban_le'] = 'gtgt'`: quyết định tập trường bắt buộc của luật `REQUIRED_FIELDS`. XML và PDF trong 2a luôn là `gtgt`.
- `vat_rate` ở mức hóa đơn khi mọi dòng cùng thuế suất (dòng hàng vẫn giữ `vat_rate` riêng).
- `field_conf: dict[str, float]`: độ tin cậy từng trường (gate cần theo từng trường, A.2). Trường `confidence` chung hiện có giữ lại, bằng giá trị nhỏ nhất trong `field_conf`.
- `source: Literal['xml', 'pdf_text'] | None`: cách đọc.

`Entry` đổi tên trường tiền cho rõ: `subtotal`, `vat_amount`, `total_amount` (thay `amount`), thêm `invoice_id` liên kết bảng `invoices` và `note`. *(Quyết của người viết spec: `amount` hiện mơ hồ giữa tổng và tiền trước thuế.)*

Độ tin cậy: XML → mọi trường đọc được là 1.0, trường thiếu là 0.0. PDF có lớp chữ → trường đọc được 0.95; không có dòng hàng nào → 0.0 (gate chuyển duyệt).

### 5.3 Cơ sở dữ liệu (`db/schema.sql`)

Bảng: `categories`, `invoices`, `invoice_items`, `entries`, `idempotency`, `audit_log` theo A.14, với tên cột tiếng Anh khớp Pydantic. Các ràng buộc giữ nguyên ý proposal:
- `invoices`: `UNIQUE (seller_tax_id, invoice_symbol, invoice_number)`, cả ba cột `NOT NULL` (SQLite coi các NULL là khác nhau trong UNIQUE, nên thiếu một cột sẽ lọt qua chống trùng); MST dài 10 hoặc 14 ký tự (13 chữ số + dấu gạch). Ba trường này nằm trong `REQUIRED_FIELDS` của `gtgt`; thiếu thì luật báo `review` để người dùng điền bằng `--edit`, và nếu vẫn approve khi thiếu thì `add_entry` trả `INVALID_INVOICE`. *(Quyết của người viết spec.)*
- `entries`: tiền `INTEGER` (`subtotal`, `vat_amount`, `total_amount`), `version INTEGER DEFAULT 1`, `category REFERENCES categories(name)`. Không có ràng buộc `total_amount = subtotal + vat_amount`; thêm cột `total_mismatch INTEGER NOT NULL DEFAULT 0` (xem 5.10).
- `audit_log`: actor, action (`add`/`update`), before/after (JSON), idempotency key, thời điểm.
- `categories` có danh sách khởi tạo (5.6); view báo cáo `v_*` để Phase 3.

`ledger-mcp` gọi `ensure_schema` lúc khởi động; `PRAGMA journal_mode=WAL`, `foreign_keys=ON`; mọi ghi trong `BEGIN IMMEDIATE`.

### 5.4 Tool

| Tool | Vào | Ra | Lỗi |
|---|---|---|---|
| `invoice.extract_invoice` | `file_uri` (đổi tên từ `image_uri`, theo ghi chú A.11) | `{invoice, meta: {source, n_items}}` | `FILE_NOT_ALLOWED`, `FILE_TOO_LARGE`, `UNREADABLE` |
| `invoice.validate_invoice` | `invoice` | `checks: list[CheckResult]` | — |
| `ledger.add_entry` | `invoice`, `category`, `idempotency_key`, `actor` | `{entry_id, created}`; gọi lại cùng key trả kết quả cũ với `created: false` | `DUPLICATE_INVOICE`, `BAD_CATEGORY`, `INVALID_INVOICE`, `DB_ERROR` |
| `ledger.update_entry` | `entry_id`, `patch` (chỉ `category`, `note`), `expected_version`, `idempotency_key`, `actor` | `{entry_id, version}` | `VERSION_CONFLICT`, `NOT_FOUND`, `INVALID_PATCH`, `BAD_CATEGORY` |
| `ledger.list_entries` | `vendor?`, `seller_tax_id?`, `invoice_symbol?`, `invoice_number?`, `from?`, `to?`, `limit` ≤ 50 | `entries` (kèm `version`) | `BAD_RANGE` |
| `ledger.list_categories` | — | `categories` | — |

`list_entries` chuyển từ Phase 3 sang 2a vì lệnh sửa cần tìm bản ghi (`find_entry`). `list_categories` là tool thay cho resource `ledger://categories` của proposal, vì graph gọi tool qua cùng một đường; đổi lại resource là việc nhỏ nếu cần.

`extract_invoice`: chỉ nhận URI do `FileStore` cấp (kiểm tên file dạng sha256, mục 4.3); xác định loại file theo magic bytes, không tin đuôi file; XML đọc bằng `defusedxml`; PDF tối đa 5 trang; file tối đa 10 MB. Tên thẻ XML theo QĐ 1450/QĐ-TCT như bảng A.11, **phải đối chiếu lại với văn bản hoặc file XML mẫu công khai trước khi code**.

`update_entry` trong 2a chỉ sửa `category` và `note` (`patch_allowed`). Số tiền, ngày, MST lấy từ hóa đơn điện tử là dữ liệu gốc, không sửa bằng lệnh nói hay gõ; hóa đơn sai thì xử lý bằng hóa đơn điều chỉnh/thay thế của người bán và ghi lại. *(Quyết của người viết spec: lệnh sửa số tiền bằng giọng nói là đường dễ ghi sai nhất.)*

`add_entry` và `update_entry` làm đúng như A.5: tự chạy lại luật (không tin agent), giao dịch, idempotency key, kiểm tra version, ghi `audit_log`. Ca `review` đã được người dùng duyệt thì `add_entry` vẫn ghi; chỉ luật mức `reject` chặn.

### 5.5 Graph

Node của 2a (A.1, bỏ `transcribe`, `qa_agent`, `gen_sql`, `run_sql`):

```
START → parse_intent ─┬─ ghi_chung_tu  → extract → check_duplicate ─┬─ đã có → reply ("đã ghi ở bút toán X")
                      │                                          └─ chưa → validate → classify → gate ─┬─ auto → write → reply → END
                      │                                                                      ├─ review → human_review
                      │                                                                      └─ reject → reply
                      ├─ sua_ban_ghi   → find_entry ─┬─ 1 bản ghi → human_review
                      │                              └─ 0 hoặc >1 → clarify → reply
                      ├─ huy_thao_tac  → cancel → reply
                      ├─ ngoai_pham_vi, truy_van_*, hoi_quy_dinh → reply (template)
                      └─ conf thấp / ambiguous → clarify (interrupt, tối đa 2 lần) → parse_intent
human_review ─┬─ approve → write
              ├─ edit    → validate → gate (bỏ qua classify; tối đa 3 vòng, quá thì reply)
              └─ reject  → reply
```

- `parse_intent`, `classify`: LLM, structured output (`ParsedCommand`, `CategoryPick`), prompt theo A.10. `classify` chỉ được chọn trong danh sách `list_categories`; tên ngoài danh sách coi như độ tin cậy 0.
- `gate`, `validate`, `write`, `reply`: thuần code, không gọi LLM. `reply` dựng câu trả lời bằng template; số tiền không đi qua LLM.
- `check_duplicate`: gọi `ledger.list_entries(seller_tax_id, invoice_symbol, invoice_number)`; đã có thì trả lời ngay, không hỏi duyệt một hóa đơn đã nằm trong sổ. `add_entry` vẫn chặn trùng bằng key và UNIQUE (hai lớp). Thiếu một trong ba trường thì bỏ qua bước này, để luật `REQUIRED_FIELDS` xử lý.
- **Vòng sửa:** `--edit` sửa được các trường đầu hóa đơn (`seller_name`, `seller_tax_id`, `invoice_symbol`, `invoice_number`, `invoice_date`, `subtotal`, `vat_amount`, `total_amount`) và `category`; không sửa dòng hàng trong 2a (dòng hàng sai thì reject rồi đưa lại file). Trường người dùng sửa nhận độ tin cậy 1.0; sửa `category` thì không chạy lại `classify`. Sau sửa chạy lại `validate` và `gate`. *(Quyết của người viết spec.)*
- **Hỏi lại (`clarify`):** dùng `interrupt()` với câu hỏi; người dùng trả lời bằng `--thread <id> --text "..."`, graph quay về `parse_intent` với câu trả lời, `clarify_count` tăng; quá 2 lần thì `cancel`. **Hủy (`huy_thao_tac`):** chỉ có nghĩa với `--thread` đang chờ (hủy lượt đó); không có `--thread` thì trả lời "không có thao tác đang chờ". *(Quyết của người viết spec.)*
- `human_review` dùng `interrupt()`; không có side effect trước `interrupt()` vì node chạy lại từ đầu khi resume (A.2).
- Checkpointer: `AsyncSqliteSaver` trên `data/checkpoints.db`, `thread_id` do CLI cấp và in ra.
- Ngưỡng tạm, đặt trong `Settings`: `CONF_MIN = 0.85`, `AUTO_LIMIT_VND = 5_000_000`, `MAX_CLARIFY = 2`, `MAX_EDIT = 3`, ngưỡng intent 0.7.
- `RetryPolicy` chỉ thử lại lỗi tạm thời (`DB_ERROR`) với cùng idempotency key (A.3).
- Idempotency key: `add_entry` = `sha256 của file` (gửi lại thường đã bị `check_duplicate` chặn trước; key là lớp thứ hai cho trường hợp thử lại); `update_entry` = `<entry_id>:<expected_version>:<hash patch>`. **Khác proposal**: proposal ghép thêm `thread_id`, khiến gửi lại cùng file ở lượt khác sinh key mới; ở đây trùng lượt khác bị chặn cả bởi key lẫn UNIQUE, và key không phụ thuộc lượt.
- Log `stage` mỗi node (A.13, dùng `logs.py` hiện có); log không chứa MST hay tên người mua chưa che (`redact_pii`).

### 5.5b Tham số luật kiểm tra

Đặt trong `Settings`, giá trị khởi đầu *(quyết của người viết spec, đối chiếu lại khi code)*: thuế suất hợp lệ `{0, 5, 8, 10}` % cộng hai mã không chịu thuế `KCT`, `KKKNT` (8% là mức giảm tạm thời theo các nghị quyết giảm thuế GTGT, phải kiểm còn hiệu lực ở ngày hóa đơn); dung sai `LINE_AMOUNT` 1 đồng mỗi dòng; `VAT_MATCH` sai số ≤ 1 đồng; `DATE_RANGE`: không ở tương lai, không cũ hơn 365 ngày.

### 5.6 Danh mục khởi tạo

`hang_hoa_mua_vao`, `nguyen_vat_lieu`, `dien_nuoc`, `thue_mat_bang`, `van_chuyen`, `van_phong_pham`, `sua_chua_bao_tri`, `dich_vu_khac`. Đặt trong `db/schema.sql` bằng `INSERT OR IGNORE`. Người dùng đã duyệt danh sách này. Thêm danh mục thì dễ; đổi tên danh mục đã có bút toán cần chuyển dữ liệu.

### 5.7 CLI

```
python -m agent.cli --file hoa_don.xml --text "ghi hóa đơn này"
  → in thread_id; hoặc kết quả ghi, hoặc thẻ duyệt (lý do + trường + danh mục) rồi thoát

python -m agent.cli --thread <id> --text "hóa đơn của công ty ABC"     # trả lời câu hỏi lại
python -m agent.cli --thread <id> --approve
python -m agent.cli --thread <id> --reject
python -m agent.cli --thread <id> --edit total_amount=1250000 --edit category=van_chuyen

python -m agent.cli --text "đổi danh mục hóa đơn 0000123 sang vận chuyển"
```

CLI lưu file vào `FileStore` rồi truyền URI cho graph; mở phiên MCP tới `invoice-mcp` và `ledger-mcp` cho mỗi lần chạy. Trạng thái dừng chờ nằm ở checkpointer, nên lệnh `--thread` là một tiến trình mới vẫn chạy tiếp được.

### 5.8 Dữ liệu test

- XML: ít nhất 4 file hóa đơn điện tử **giả** theo cấu trúc QĐ 1450: hợp lệ; lệch tổng tiền; thiếu MST; cùng số hóa đơn với file hợp lệ (để thử trùng). Đặt trong `tests/fixtures/einvoice/`.
- PDF có lớp chữ: ít nhất 1 file giả có bảng hàng hóa tiếng Việt, tạo một lần rồi commit file nhỏ.
- Không dùng hóa đơn thật (có MST và tên thật).

### 5.9 Kiểm chứng

- Unit: mọi luật A.4 (đạt và vi phạm), `parse_einvoice_xml`, `parse_pdf_text`, `sniff`, `LocalFileStore` (chặn `../`), `Ledger` (trùng, version, idempotency).
- Contract test mỗi tool qua MCP stdio thật: đúng đầu ra và đúng mã lỗi.
- E2E (model giả, server thật qua stdio): XML hợp lệ → `auto` → 1 bút toán; XML lệch tổng → dừng → approve / edit / reject, mỗi nhánh kiểm trạng thái DB cuối; gửi lại cùng file → không thêm bút toán; lệnh sửa → dừng → approve → `version` tăng, có `audit_log`; resume bằng một tiến trình CLI khác.
- Chạy tay với LLM thật qua CLI trên hóa đơn giả: ghi lại kết quả vào sổ tiến độ, không tính là test tự động.

### 5.10 Hóa đơn lệch tổng tiền được duyệt

Người dùng quyết: khi `TOTAL_MATCH` (hoặc `VAT_MATCH`) lệch mà người dùng vẫn approve, sổ **ghi đúng các số như trên hóa đơn** và đặt `total_mismatch = 1`. Hóa đơn điện tử là chứng từ gốc nên không tự sửa số. Báo cáo (Phase 3) dùng `total_amount` làm số tiền thanh toán. Nếu người dùng `--edit` số tiền cho khớp thì cờ tính lại theo số mới. `audit_log` ghi lý do duyệt (`reasons`).

## 6. Những gì người dùng đã quyết

- Nhận cả hóa đơn điện tử lẫn ảnh biên lai; **ưu tiên XML/PDF hóa đơn điện tử**.
- Tách Phase 2: làm 2a (XML/PDF, lệnh gõ chữ) trước; `speech-mcp` và VLM là 2b.
- OCR nhắm hóa đơn GTGT; MC-OCR (biên lai) chỉ là dữ liệu phụ cho phần đọc ảnh ở 2b.
- Hóa đơn lệch tổng được duyệt: ghi đúng số trên hóa đơn, kèm cờ `total_mismatch` (5.10).
- Danh mục khởi tạo: 8 danh mục ở 5.6.
- Chấp nhận các quyết định của người viết spec được đánh dấu trong tài liệu (5.2, 5.3, 5.4, 5.5, 5.5b).

## 7. Để lại cho người làm (quyết khi code)

- Tên hàm, cách tách node trong `agent/`, cách viết model giả cho test.
- Cách khớp tiêu đề cột bảng PDF (A.11 gợi ý khớp từ khóa không dấu).
- Thư viện tạo file PDF fixture (một lần, không vào `requirements.txt` nếu chỉ dùng tạo fixture).
- Định dạng thẻ duyệt in ra CLI.
- Tên thẻ XML chính xác sau khi đối chiếu QĐ 1450.

## 8. Cập nhật proposal (md + docx) khi xong

- Mục 9: tách dòng Phase 2 thành 2a và 2b.
- A.3: `extract_invoice` nhận `file_uri`; thêm `list_categories`; `list_entries` thuộc 2a.
- A.5: idempotency key không ghép `thread_id`.
- A.14: tên cột tiếng Anh khớp Pydantic; bỏ CHECK tổng tiền, thêm `total_mismatch`.
- A.4/A.5: `check_duplicate` trước gate; `update_entry` chỉ sửa `category`, `note`.
- Phụ lục B: một dòng cho mỗi thay đổi trên, ngày hoàn thành.
