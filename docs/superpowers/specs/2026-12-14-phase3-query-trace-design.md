# Phase 3: Hỏi đáp trên sổ, hỏi quy định, khung chat và trace

Ngày: 14/12/2026. Nguồn: proposal mục 4.1, 9 (dòng Phase 3), A.1, A.3, A.9, A.10. Nền: Phase 2a (nhánh `phase2a-ledger-flow`, đã merge vào `master`).

## 1. Mục đích

Người dùng hỏi bằng câu thường và nhận câu trả lời lấy từ sổ thật và kho quy định thật:

- **Tổng hợp:** "Tháng này chi bao nhiêu cho văn phòng phẩm?"
- **Tra cứu:** "Hóa đơn của công ty ABC tháng trước"
- **Quy định:** "Hóa đơn thiếu MST người mua có được tính chi phí không?"

Người dùng muốn **tự đặt câu hỏi và thử ngay** trên một chỗ nhập, và câu trả lời phải đến từ **agent thật** (LLM thật, MCP server thật, DB thật), không phải câu soạn sẵn. Phase này cũng đưa Langfuse vào để xem từng lượt agent làm gì, với điều kiện trace không chứa MST.

## 2. Mục tiêu, không làm, thất bại nếu

**Mục tiêu**

1. Ba loại câu hỏi trên đi qua `qa_agent`: một agent con kiểu ReAct, chỉ có tool đọc, tự chọn tool.
2. Tool mới `ledger.query_summary`; `list_entries` sửa để tra cứu dùng được (mục 5.3).
3. Cụm thời gian tiếng Việt đổi ra khoảng ngày bằng code tất định (`core/periods.py`), không để LLM tính ngày.
4. Khung chat trong terminal `python -m agent.chat`: mở một lần, gõ liên tục; gõ được cả câu hỏi, lệnh ghi hóa đơn và lệnh duyệt.
5. Langfuse Cloud (vùng US); mỗi lượt là một trace; trace đã che MST/SĐT trước khi gửi; có test chứng minh. (Ban đầu chọn Docker local; người dùng đổi sang Cloud ngày 14/12/2026.)
6. Thử `FILE_STORE=supabase` với hóa đơn giả.
7. Script kiểm nhanh với LLM thật (chạy tay, không nằm trong pytest).
8. Sổ demo riêng `data/ledger_demo.db` nạp sẵn hóa đơn giả để thử hỏi đáp; sổ `data/ledger.db` không bị đụng tới.

**Không làm (Phase 3)**

- Nhánh SQL tự do (`gen_sql`, `run_report`, view báo cáo, `set_authorizer`, sqlglot): **Phase 3b**. Intent `truy_van_tu_do` (so sánh giữa kỳ, xếp hạng, nhiều điều kiện) trả lời mẫu: "Câu hỏi so sánh/xếp hạng chưa hỗ trợ (Phase 3b)."
- Nhớ lịch sử hội thoại: mỗi câu hỏi là một lượt độc lập ("còn tháng trước?" không hiểu ngữ cảnh). Để sau MVP như proposal.
- Giao diện web (`api.py`, `demo_ui.py`): Phase 5.
- Score Langfuse (`gate_decision`, `review_action`, `fields_corrected`) và experiment eval: Phase 4. Phase 3 chỉ có trace.
- Giọng nói, ảnh: 2b.

**Thất bại nếu** (dù test xanh)

- Câu trả lời có số tiền không lấy từ kết quả tool (LLM cộng nhẩm, đoán).
- Câu trả lời quy định không nêu văn bản và Điều/Khoản, hoặc trích văn bản đã hết hiệu lực (NĐ 123, NĐ 70).
- `qa_agent` ghi hoặc sửa được sổ bằng bất cứ cách nào.
- Trace trên Langfuse còn MST hoặc SĐT ở bất kỳ span nào.
- Khung chat phải khởi động lại server sau mỗi câu, hoặc treo khi một tool lỗi.

## 3. Ràng buộc

- Giữ ràng buộc từ 2a: `core/` không import MCP/LangGraph/LangChain; test không gọi LLM thật; tiền là số nguyên đồng; `CheckResult.detail` và log không có dãy số MST.
- **Dữ liệu ra ngoài.** Trong khung chat, kết quả tool (tên nhà cung cấp, số tiền, MST người bán) được gửi lên endpoint LLM miễn phí trong `.env`. Chấp nhận được vì sổ chỉ có hóa đơn giả MST "99". Ghi vào README/proposal: **trước khi sổ có hóa đơn thật**, phải che MST trong kết quả tool gửi cho LLM hoặc dùng LLM chạy trên máy. Phase 3 không làm việc che này.
- Langfuse Cloud (`https://us.cloud.langfuse.com`): trace rời máy, nên MST/SĐT phải được che trong process trước khi export (hook `mask_otel_spans`). Prompt, tên nhà cung cấp, số tiền vẫn được gửi; chấp nhận được vì chỉ dùng hóa đơn giả.
- Supabase chỉ nhận hóa đơn giả. Bucket để private.
- Windows, `.venv`, Python 3.11. Phiên bản gói cố định trong `requirements.txt`.

## 4. Các cách đã cân nhắc

| Quyết định | Các cách | Chọn | Lý do |
| --- | --- | --- | --- |
| Phần trả lời câu hỏi | (A) `qa_agent` ReAct tự chọn tool, như A.1; (B) code chọn đúng một tool theo intent, LLM chỉ diễn đạt; (C) trộn hai cách | **A** (người dùng chọn) | Trả lời được câu cần nhiều tool; là "agent thật". B không trả lời được câu gộp; C phải duy trì hai luồng. Rủi ro gọi sai tham số được chặn bằng ngày do code tính và server kiểm tham số. |
| Chỗ nhập câu hỏi | (a) khung chat terminal; (b) trang Streamlit | **a** (người dùng chọn) | Nhanh, dùng lại code CLI, server giữ mở. Streamlit kéo `api.py` của Phase 5 lên sớm. |
| Langfuse | (a) Docker trên máy; (b) Cloud; (c) hoãn | **b** (người dùng chọn lại, 14/12) | Không phải chạy Docker; dữ liệu đã che MST/SĐT trước khi gửi. Ban đầu chọn (a). |
| SQL tự do | (a) Phase 3b; (b) làm luôn; (c) bỏ | **a** (người dùng chọn) | Phase 3 xong sớm; phần rủi ro bảo mật nhất có spec riêng. |
| Supabase | thử ở Phase 3 / để sau | **thử ở Phase 3** (quyết định của người viết spec) | `.env` đã có khóa; proposal đặt ở Phase 3. Mặc định vẫn `local`. |

## 5. Thiết kế

### 5.1 Intent và đường đi trong graph

Giữ 7 intent hiện có. Đổi nghĩa trong `agent/prompts/parse_intent.md` cho khớp proposal 4.1:

| Intent | Nghĩa | Đi tới |
| --- | --- | --- |
| `truy_van_tong_hop` | Tổng hợp **và tra cứu** bút toán (tổng chi, liệt kê hóa đơn của X) | `qa_agent` |
| `hoi_quy_dinh` | Hỏi quy định hóa đơn, thuế | `qa_agent` |
| `truy_van_tu_do` | So sánh giữa kỳ, xếp hạng, nhiều điều kiện | `reply` (mẫu "chưa hỗ trợ, Phase 3b") |

Câu hỏi gộp (vừa số liệu vừa quy định) chọn `truy_van_tong_hop`; `qa_agent` tự gọi đủ tool. `parse_intent` thêm slot `period_texts: list[str]`: **chép nguyên** cụm thời gian người dùng nói ("tháng trước", "quý 3"), không tự đổi ra ngày.

Đường đi: `parse_intent` → `route_intent` → `qa_agent` → `reply` → END. `qa_agent` không có `interrupt`, không gọi tool ghi. `UNSUPPORTED_INTENTS` còn `truy_van_tu_do`. Ngưỡng `intent_min_conf` và `clarify` giữ như 2a; câu hỏi lại cho intent hỏi đáp: "Bạn muốn hỏi số liệu trong sổ hay hỏi quy định?"

**Trả lời câu hỏi lại giữ câu gốc** (quyết định của người viết spec): hiện `clarify` thay `text` bằng câu trả lời, nên "số liệu" làm mất câu hỏi gốc. Đổi thành `text = "<câu gốc>\n(Người dùng nói thêm: <câu trả lời>)"` cho mọi intent, kể cả `ghi_chung_tu` và `sua_ban_ghi` của 2a; sửa test 2a tương ứng.

`AgentState` thêm `periods: list[DateRange]` và `tools_used: list[str]` (tên tool `qa_agent` đã gọi, để khung chat hiện).

### 5.2 Đổi cụm thời gian ra ngày: `core/periods.py`

`normalize_period(text: str, today: date) -> DateRange | None`, `DateRange(date_from: str, date_to: str)` (ISO, hai đầu tính cả). `today` lấy theo giờ Việt Nam (`Asia/Ho_Chi_Minh`) ở phía agent; `core/` nhận `today` qua tham số.

Phải nhận (không phân biệt hoa thường, có dấu hoặc không dấu):

| Cụm | Ví dụ với hôm nay 14/12/2026 |
| --- | --- |
| hôm nay, hôm qua | 14/12; 13/12 |
| tuần này, tuần trước (thứ Hai → Chủ nhật) | 14/12–20/12; 07/12–13/12 |
| tháng này, tháng trước | 01/12–31/12; 01/11–30/11 |
| tháng N, tháng N/YYYY, tháng N năm YYYY | tháng 3 → 01/03/2026–31/03/2026 |
| quý này, quý trước, quý N, quý N/YYYY | quý 3 → 01/07–30/09/2026 |
| năm nay, năm ngoái/năm trước, năm YYYY | 01/01–31/12 |
| N ngày qua / N ngày gần đây | 7 ngày qua → 08/12–14/12 |
| từ DD/MM[/YYYY] đến DD/MM[/YYYY] | khoảng ghi rõ |

"tháng N" không ghi năm mà N lớn hơn tháng hiện tại: lấy năm trước ("tháng 12" khi đang tháng 3/2027 → 12/2026). Khoảng kết thúc sau hôm nay giữ nguyên (tháng này đến 31/12), không cắt.

Cụm không nhận được → `None`. Node `qa_agent` khi có cụm `None` **không gọi LLM**, trả lời mẫu: "Tôi chưa hiểu khoảng thời gian '<cụm>'. Bạn nói rõ, ví dụ 'tháng 11/2026' hoặc 'từ 01/11 đến 15/11'." Không có cụm thời gian nào → `periods = []`, tool gọi không lọc ngày, và câu trả lời phải nói là tính trên toàn bộ sổ (ghi trong prompt).

### 5.3 Tool của `ledger-mcp`

**Mới: `query_summary(date_from?, date_to?, category?, group_by="none")`** trong `core/ledger.py` và `servers/ledger.py`.

- Tên tham số `date_from`/`date_to` (khác `from`/`to` ở A.3 vì `from` là từ khóa Python; cùng tên với `list_entries`). Ghi thay đổi vào proposal.
- `group_by ∈ {"none", "category", "month", "vendor"}`; `month` nhóm theo `strftime('%Y-%m', entry_date)`.
- Trả `{"rows": [{"key": str|None, "count": int, "subtotal": int, "vat_amount": int, "total_amount": int}], "date_from", "date_to"}`. Không có bút toán → `rows` rỗng (không phải lỗi).
- Lỗi: `BAD_RANGE` (ngày sai định dạng, `date_from > date_to`), `BAD_GROUP_BY`, `BAD_CATEGORY` (danh mục không có trong `categories`).
- SQL có tham số; tổng tính trong SQLite trên cột INTEGER.

**Sửa `list_entries`** (gộp ba lỗi nhỏ đã hoãn từ review 2a vì tra cứu cần chúng):

- `vendor` khớp **một phần, không phân biệt hoa thường** (`"abc"` khớp `"Công ty TNHH ABC"`). So khớp không dấu là việc của người dựng (mục 8).
- `invoice_number` so **bỏ số 0 đầu** (`"123"` khớp `"0000123"`). Áp dụng cho cả `find_entry` của luồng sửa bút toán.
- `limit` < 1 → `BAD_RANGE` (hiện SQLite coi `LIMIT -1` là không giới hạn).
- Kết quả thêm trường `total` = số bút toán khớp (trước `LIMIT`), để câu trả lời nói được "còn N bút toán nữa".

`check_duplicate` không lọc theo vendor nên không bị khớp một phần ảnh hưởng. Quy tắc bỏ số 0 đầu áp dụng cả kiểm trùng (`list_entries` và SQL trong `add_entry`), vì PDF và XML của cùng hóa đơn có thể khác số 0 đầu.

### 5.4 `qa_agent`

- Dựng bằng `langchain.agents.create_agent` với `ChatOpenAI` của endpoint trong `.env`, `system_prompt` từ `agent/prompts/qa_agent.md` (nội dung theo proposal A.10, cập nhật tên tham số), `middleware=[ModelCallLimitMiddleware(run_limit=6)]`.
- **Tool đọc:** `query_summary`, `list_entries`, `list_categories` (để LLM đổi "văn phòng phẩm" → `van_phong_pham`), `search_rules`. Nạp với `handle_tool_errors=True` để lỗi tool (`BAD_RANGE`, `NO_RESULT`...) quay về cho LLM đọc và sửa. Tool ghi (`add_entry`, `update_entry`) **không** nằm trong danh sách; có test khẳng định điều này.
- Tin nhắn gửi agent: `<periods>` (các khoảng ngày đã chuẩn hóa, kèm cụm gốc) và `<question>` (câu của người dùng).
- Câu trả lời cuối của LLM là `reply` (khác luồng ghi sổ dùng template). Đây là chỗ duy nhất LLM viết câu trả lời cho người dùng.
- **Hết lượt gọi** (vượt 6 lần gọi model) hoặc endpoint lỗi/timeout: `reply` mẫu "Chưa trả lời được câu này (agent dừng sau 6 bước / LLM không phản hồi). Thử hỏi gọn hơn." và `outcome = "error:QA_LIMIT"` hoặc `"error:LLM_UNAVAILABLE"`. Không treo khung chat.
- `tools_used` lấy từ các `ToolMessage` trong kết quả.
- **Kiểm sau khi LLM trả lời** (quyết định của người viết spec; code kiểm, không sửa câu trả lời):
  - Mỗi số tiền trong `reply` (số có từ 4 chữ số trở lên, dạng `1.250.000` hoặc `1250000`) phải xuất hiện trong kết quả của một `ToolMessage`. Số không tìm thấy → giữ nguyên câu trả lời, nối thêm dòng cảnh báo "⚠ Số liệu <số> không có trong kết quả tra sổ, hãy kiểm lại." và `outcome = "warn:UNSOURCED_NUMBER"`.
  - Nếu `search_rules` đã được gọi và trả kết quả, `reply` phải nhắc ít nhất một cặp văn bản + Điều có trong kết quả đó; không có → nối cảnh báo "⚠ Câu trả lời chưa trích Điều/Khoản." và `outcome = "warn:NO_CITATION"`.
  - Prompt dặn LLM không tự cộng: cần tổng nhiều danh mục thì gọi `query_summary` với `group_by`/không lọc danh mục. LLM vẫn tự cộng thì cảnh báo trên hiện ra.
- **Cách tiêm vào graph:** `build_graph` nhận thêm một đối tượng `qa` có `async def answer(question: str, periods: list[DateRange]) -> QAResult(reply, tools_used)`. Bản thật bọc `create_agent`; test truyền bản dùng **model giả có tool call theo kịch bản** chạy qua `create_agent` thật và MCP server thật (mục 7).

### 5.5 Khung chat: `python -m agent.chat`

- Khởi động: đọc `.env`, mở một lần ba server `invoice`, `ledger`, `regulation` (giữ phiên đến khi thoát), mở checkpointer, dựng graph. In "Đang nạp model quy định..." trong lúc `regulation-mcp` khởi động, rồi dòng hướng dẫn lệnh.
- Mỗi dòng gõ vào:

| Gõ | Việc |
| --- | --- |
| câu thường | lượt mới, thread mới |
| `/file <đường dẫn> <lệnh>` | lượt mới có file (cùng kiểm tra đuôi/kích thước như CLI) |
| `/approve`, `/reject`, `/edit k=v [k=v ...]` | trả lời lượt đang chờ duyệt |
| câu thường khi đang chờ `clarify` | là câu trả lời cho câu hỏi lại |
| `/huy` | bỏ lượt đang chờ (không ghi gì) |
| `/thoat`, Ctrl+C, Ctrl+Z/EOF | đóng server, thoát |

- Khi có lượt đang chờ duyệt, câu thường không phải lệnh duyệt → nhắc "Đang chờ duyệt: /approve, /reject, /edit hoặc /huy."
- Sau mỗi câu trả lời in một dòng phụ: tool đã gọi, thời gian, và link trace Langfuse nếu đang bật, ví dụ `(query_summary, list_categories · 4,1 s · http://localhost:3000/trace/...)`.
- Lỗi của một lượt (tool lỗi, LLM timeout) in thông báo và **quay lại dấu nhắc**; không thoát chương trình. Server MCP chết giữa chừng → báo "Server <tên> đã dừng, mở lại khung chat" rồi thoát có mã lỗi.
- Nhập tiếng Việt có dấu trên PowerShell phải đúng UTF-8 (cấu hình `stdin`/`stdout` khi khởi động).
- Dùng chung logic với `agent/cli.py` (kiểm tra file, `_parse_edits`, `_resume_value`, `_render_pending`): tách phần chung ra để cả hai gọi, không chép. `agent.cli` vẫn chạy như cũ.

### 5.6a Sổ demo: `scripts.seed_ledger` và `--demo`

Người dùng chọn sổ demo riêng.

- `python -m scripts.seed_ledger [--db data/ledger_demo.db]` đọc `data/synth_invoices/labels.jsonl`, lấy các hóa đơn `fault == "ok"` (khoảng 100 hóa đơn, trải 300 ngày, đủ 6 danh mục), đọc file XML tương ứng bằng `parse_einvoice_xml`, ghi bằng `Ledger.add_entry` với danh mục theo nhãn, `actor="seed"`, `idempotency_key` = sha256 của file. Chạy lại không tạo bản trùng. In số đã ghi / bỏ qua.
- Script **từ chối** chạy khi `--db` trỏ tới `data/ledger.db` (sổ của người dùng).
- `python -m agent.chat --demo` dùng `data/ledger_demo.db` và `data/checkpoints_demo.db` (lượt chờ duyệt của sổ demo không lẫn với sổ thật); chưa có sổ demo thì báo lệnh seed cần chạy. Không có `--demo` thì dùng `DATABASE_PATH` như cũ. Đường dẫn truyền cho `ledger-mcp` qua `server_env` như 2a.
- Ghi chú: hóa đơn được ghi thẳng bằng `Ledger.add_entry` (vẫn chạy lại 9 luật ở server), không qua gate và không gọi LLM.

### 5.6 Script kiểm nhanh với LLM thật

`python -m scripts.smoke_qa [--questions eval/qa_smoke.jsonl]`: chạy khoảng 10 câu mẫu (tổng hợp, tra cứu, quy định, gộp, ngoài phạm vi, tự do) qua agent thật trên `data/ledger.db` hiện có. Mặc định chạy trên sổ demo. Mỗi câu in câu trả lời, tool đã gọi, và so với `expected_tools` trong file: đếm số câu gọi đủ tool mong đợi. Với câu tổng hợp, file câu hỏi có `expected_sql` (một câu SELECT trên sổ demo); script chạy câu đó, in đáp án đúng cạnh câu trả lời và đánh dấu câu trả lời có chứa đúng số tiền hay không. Ngày trong `expected_sql` tính tương đối theo hôm nay để không lỗi thời. Không chấm văn phong (việc của Phase 4). Không nằm trong pytest.

### 5.7 Langfuse (Cloud)

- SDK `langfuse==5.3.0`, tích hợp LangChain (`CallbackHandler`), không viết span tay. `Settings`: `langfuse_public_key` (là mã project), `langfuse_secret_key`, `langfuse_base_url="https://us.cloud.langfuse.com"`. Thiếu khóa → không trace, không lỗi.
- **Mỗi lượt một trace:** `CallbackHandler` mới mỗi lượt; `session_id = thread_id`; tên trace `ledger-turn`, `ledger-resume`, `qa-turn`; tên generation `parse-intent`, `classify-category`, `answer-question`.
- **Che dữ liệu:** hook `mask_otel_spans` chạy `redact_pii` trên mọi thuộc tính chuỗi (giải JSON nếu được) lúc export, trước khi rời process.
- **Test che MST:** chỉ chạy khi `RUN_LANGFUSE_IT=1` (cần mạng); đọc lại observation qua API v2.

### 5.8 Supabase FileStore

- `core/file_store.py` thêm `SupabaseFileStore` cùng giao diện `save(data, suffix) -> uri`, `read(uri) -> bytes`; URI `supabase:<sha256><suffix>`; cùng kiểm tra đuôi `.xml`/`.pdf`. `core/` không import `supabase` ở đầu module (chỉ import khi tạo store) để test không cần mạng.
- Hàm `make_file_store(settings)` chọn theo `FILE_STORE` (`local` | `supabase`); `agent/cli.py`, `agent/chat.py`, `servers/invoice.py` dùng hàm này. `server_env` chỉ truyền `SUPABASE_*` cho `invoice-mcp` khi `FILE_STORE=supabase`.
- Lỗi mạng/khóa sai → `FILE_STORE_ERROR` (lỗi rõ ràng, không treo).
- Kiểm: unit test với client giả; một script tay `python -m scripts.smoke_supabase` lưu rồi đọc lại một hóa đơn giả trong `data/synth_invoices` và chạy `extract_invoice` qua URI supabase.

## 6. Xử lý lỗi

| Tình huống | Kết quả người dùng thấy |
| --- | --- |
| Cụm thời gian không đổi được | Câu hỏi lại theo mẫu (5.2), không gọi LLM |
| Tool trả `BAD_RANGE`/`BAD_CATEGORY`/`NO_RESULT` | LLM đọc lỗi, thử lại hoặc nói không tìm thấy |
| Vượt 6 lần gọi model | Mẫu `QA_LIMIT` |
| Endpoint LLM lỗi, timeout | Mẫu `LLM_UNAVAILABLE`; khung chat vẫn chạy |
| Langfuse tắt hoặc không kết nối được | Lượt vẫn chạy bình thường; trace bỏ qua (log cảnh báo một lần) |
| Supabase lỗi | `FILE_STORE_ERROR` |

## 7. Kiểm thử

- `core/periods.py`: mỗi dòng bảng 5.2 một ca, gồm biên năm (tháng 1 hỏi "tháng trước", quý 1 hỏi "quý trước"), năm nhuận (tháng 2/2028), cụm không dấu, cụm không nhận được.
- `query_summary`: từng `group_by`, sổ rỗng, ba lỗi; tổng khớp tổng tính tay trên dữ liệu test.
- `list_entries`: khớp một phần vendor, bỏ số 0 đầu, `limit` âm, `total`; `check_duplicate` vẫn so chính xác.
- **Kiểm sau trả lời:** số có trong kết quả tool → không cảnh báo; số bịa → `warn:UNSOURCED_NUMBER`; có `search_rules` mà không trích → `warn:NO_CITATION`.
- **Clarify giữ câu gốc:** hỏi lại rồi trả lời "số liệu" → `parse_intent` nhận câu gốc kèm câu trả lời; test 2a về clarify sửa theo.
- **Graph với `qa_agent` thật, LLM giả:** model giả trả tool call theo kịch bản, chạy qua `create_agent` thật và `ledger-mcp`/`regulation-mcp` thật (hoặc bản regulation dùng kho nhỏ trong test). Kiểm: câu trả lời đi ra `reply`; `tools_used` đúng; tool lỗi quay về cho model; vượt giới hạn ra `QA_LIMIT`; `qa_agent` không thấy tool ghi.
- **Khung chat:** chạy hàm vòng lặp với dòng nhập giả: câu hỏi → trả lời; `/file` → chờ duyệt → `/approve` ghi sổ; lệnh sai khi đang chờ; `/huy`; lỗi một lượt không thoát vòng lặp.
- **Langfuse:** unit test `mask_span_attributes` trên thuộc tính dạng span (JSON lồng, chuỗi có MST cách quãng, `+84...`). Test tích hợp (chỉ chạy khi `RUN_LANGFUSE_IT=1`): chạy một lượt ghi hóa đơn giả có MST `0312345678` và SĐT, `flush`, đọc trace qua API, khẳng định không còn dãy số đó ở bất kỳ observation nào.
- Supabase: unit với client giả; script tay ở 5.8.
- `seed_ledger`: trên DB tạm, ghi đúng số hóa đơn `ok`, chạy lại không tăng; từ chối `data/ledger.db`.
- Toàn bộ suite xanh; test không gọi LLM thật, không cần mạng (trừ test Langfuse tự skip).

## 8. Để người dựng quyết định

- Cách làm model giả có tool call cho `create_agent` (lớp con của fake chat model có `bind_tools`, hoặc cách khác), miễn là vòng lặp `create_agent` và MCP server thật được chạy trong test.
- `regulation-mcp` trong test graph: dùng kho thật trong `data/rag` (skip khi thiếu) hay kho nhỏ dựng trong test.
- So khớp vendor không dấu (dùng `normalize_text` có sẵn) hay chỉ không phân biệt hoa thường.
- Có đặt `HF_HUB_OFFLINE=1` cho `regulation-mcp` khi model đã có trong cache để tránh gọi mạng mỗi lần tìm (vấn đề còn mở từ Phase 1).
- Bố cục chữ của khung chat, miễn có đủ các thông tin ở 5.5.

## 9. Cập nhật proposal

Sửa cả `.md` và `.docx` (sửa tại chỗ, giữ style), ghi Phụ lục B:

- Mục 9: tách dòng Phase 3 thành 3 và 3b (SQL tự do); thêm khung chat.
- A.3: tham số `query_summary` là `date_from`/`date_to`, `group_by` có giá trị cho phép; `list_entries` khớp một phần vendor, bỏ số 0 đầu số hóa đơn, có `total`.
- A.1/A.10: `truy_van_tu_do` trả "chưa hỗ trợ" đến Phase 3b; `list_categories` là tool đọc của `qa_agent`.
- A.9: Langfuse Cloud, che MST bằng `mask_otel_spans` lúc export; score để Phase 4.
- Mục 4.3 hoặc A.14: lưu ý dữ liệu sổ gửi LLM ngoài, phải che MST trước khi dùng hóa đơn thật.

## 10. Xong khi

1. Trong khung chat `--demo`, với LLM thật, trả lời đúng (số tiền khớp đáp án SQL của `smoke_qa`): một câu tổng hợp có khoảng thời gian, một câu tra cứu theo nhà cung cấp, một câu quy định có trích văn bản và Điều/Khoản, một câu gộp số liệu và quy định.
2. Trong cùng phiên chat ghi được một hóa đơn giả qua `/file` và duyệt bằng `/approve`.
3. Trace các lượt trên hiện trên Langfuse Cloud, không còn MST/SĐT; test che MST xanh khi chạy với `RUN_LANGFUSE_IT=1`.
4. `scripts.smoke_supabase` chạy được với bucket thật.
5. `scripts.smoke_qa` chạy hết bộ câu mẫu; số câu gọi đủ tool mong đợi được ghi lại (chưa đặt ngưỡng).
6. Toàn bộ pytest xanh; proposal md + docx đã cập nhật.

Làm trên nhánh mới `phase3-query-trace` tách từ `master` sau khi merge 2a xong.
