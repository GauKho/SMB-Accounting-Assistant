# Phase 3b: Câu hỏi tự do bằng SQL chỉ đọc

Ngày: 15/12/2026. Nguồn: proposal mục 4.1, 4.3 (dòng SQL injection), 9 (dòng 3b), A.1, A.3, A.10, A.11 (đối chiếu repo `D:\ONTAP9TR\buoi26-thuc-hanh-dag`). Nền: Phase 3 (nhánh `phase3-query-trace`).

## 1. Mục đích

Phase 3 trả lời được câu tổng hợp, tra cứu và quy định bằng các tool có tham số. Những câu cần phép tính mà tool có sẵn không làm được thì agent đang từ chối ("chưa hỗ trợ, Phase 3b"):

- **So sánh giữa các kỳ:** "So sánh chi quý 3 và quý 2 theo danh mục"
- **Theo mặt hàng:** "Quý này mua mặt hàng nào nhiều tiền nhất?" (sổ có dòng hàng trong `invoice_items`, nhưng chưa tool nào đọc)
- **Tỉ lệ:** "Điện nước chiếm bao nhiêu phần trăm tổng chi năm nay?"
- **Nhiều điều kiện:** "Nhà cung cấp nào tháng nào cũng có hóa đơn trên 10 triệu?"

Phase 3b thêm một nhánh trong graph theo khung DAG text-to-SQL của repo buổi 26: LLM viết một câu `SELECT`, server kiểm và chạy chỉ đọc, lỗi thì đưa lại cho LLM sửa, tối đa 3 lần. Khác repo mẫu ở chỗ chạy SQL (bốn lớp chặn) và chỗ trả lời (code in bảng, LLM chỉ nhận xét).

## 2. Mục tiêu, không làm, thất bại nếu

**Mục tiêu**

1. Intent `truy_van_tu_do` đi nhánh `gen_sql` → `run_sql` → `reply`, có vòng sửa lỗi tối đa 3 lần.
2. Tool `ledger.run_report` chạy một câu `SELECT` trên view báo cáo, qua bốn lớp chặn độc lập (mục 5.3).
3. Câu trả lời chọn theo số dòng kết quả: 1–3 dòng → câu trả lời bằng chữ, số chép từ bảng và được code kiểm khớp từng ô; nhiều hơn → câu nhận xét bằng lời không có số + bảng do code in. Luôn kèm mô tả truy vấn.
4. Chừa chỗ cho nhiều loại DB: kiểm SQL nhận loại SQL (dialect) từ cấu hình; mở kết nối báo cáo nằm sau một hàm riêng. Chỉ SQLite chạy thật.
5. Câu "nhiều nhất / ít nhất theo một chiều" (danh mục, tháng, nhà cung cấp) chuyển sang `qa_agent` dùng `query_summary`, không đi `gen_sql`.
6. Sửa prompt `qa_agent` theo kết quả `smoke_qa` Phase 3: tra quy định theo khái niệm, không gọi tool thừa, không dùng markdown.
7. Bộ câu hỏi `eval/qa_smoke.jsonl` có thêm câu tự do kèm đáp án SQL.

**Không làm (Phase 3b)**

- Kết nối thật tới PostgreSQL/Supabase/MySQL (chỉ chừa chỗ, mục 5.4).
- Vẽ biểu đồ (repo mẫu có `drawing_chart`): để giao diện Streamlit ở Phase 5.
- Code tự tính phần so sánh (chênh lệch, dòng lớn nhất) cho LLM nhận xét: để sau nếu nhận xét hay sai.
- Câu gộp SQL tự do + quy định trong một lượt (chỉ đi được một nhánh).
- Nhớ lịch sử hội thoại; `tenant_id` (sổ một cửa hàng, không có cột tenant).

**Thất bại nếu** (dù test xanh)

- Một câu SQL do LLM viết ghi, xóa, đổi được sổ, hoặc đọc được bảng gốc ngoài view (kể cả `seller_tax_id`, `buyer_tax_id`).
- Số trong bảng trả lời khác kết quả SQL thật; câu trả lời bằng chữ có số không khớp ô nào của bảng mà vẫn hiện ra; hoặc câu nhận xét (kết quả nhiều dòng) có số mà vẫn hiện ra.
- Một câu SQL chạy mãi làm treo khung chat.
- Câu đơn giản mà Phase 3 đã trả lời đúng ("tháng này chi bao nhiêu") bị đẩy sang `gen_sql`.

## 3. Ràng buộc

- Giữ ràng buộc Phase 3: `core/` không import MCP/LangGraph/LangChain; test không gọi LLM thật, không cần mạng; tiền là số nguyên đồng; log/trace không có dãy số MST.
- **Dữ liệu ra ngoài.** `gen_sql` chỉ nhận câu hỏi, khoảng ngày và schema view (không có dữ liệu sổ). Bước nhận xét nhận bảng kết quả (tên nhà cung cấp, mặt hàng, số tiền): như `qa_agent`, chỉ chấp nhận vì sổ demo toàn hóa đơn giả. View không có cột MST.
- Thư viện mới duy nhất: `sqlglot` (cố định phiên bản trong `requirements.txt`). Không dùng SQLAlchemy ở phase này (mục 4).
- Truy cập DB vẫn chỉ qua `ledger-mcp`; agent không mở file sổ.

## 4. Các cách đã cân nhắc

| Quyết định | Các cách | Chọn | Lý do |
| --- | --- | --- | --- |
| Chỗ đặt phần viết SQL | (1) nhánh riêng trong graph như repo mẫu; (2) `run_report` làm tool của `qa_agent` | **1** (người dùng chọn) | Bám repo mẫu và proposal; tách rõ câu nào code viết SQL sẵn, câu nào LLM viết; vòng sửa lỗi có bộ đếm riêng, dễ kiểm thử. (2) gộp được câu ghép nhưng khó kiểm soát việc LLM viết SQL cho cả câu đơn giản. |
| Ai viết câu trả lời | (A) code template; (B) LLM viết từ bảng như repo mẫu; (C) code in bảng + LLM nhận xét | **C** (người dùng chọn) | Số luôn đúng vì code in; vẫn có câu trả lời tự nhiên; nhận xét sai thì bảng ngay dưới để đối chiếu. |
| Câu nhận xét có được viết số | (a) được, kiểm chặt mọi số; (b) không viết số, chỉ nhận xét bằng lời | **b** cho kết quả nhiều dòng (người dùng chọn) | Số đã có trong bảng; câu so sánh vẫn có nhận xét mà không cần nới việc kiểm. (a) làm phần lớn nhận xét so sánh bị bỏ vì chênh lệch không có trong bảng. |
| Kết quả ít dòng trả lời bằng chữ hay bảng | chữ / bảng + nhận xét | **chữ khi 1–3 dòng** (người dùng chọn) | Câu ngắn đọc tự nhiên hơn bảng một ô, và sau này đọc được bằng giọng nói (2b). An toàn vì LLM chỉ chép số từ bảng và code kiểm khớp từng ô; sai thì in bảng. |
| Nhiều loại DB | chỉ SQLite / chừa chỗ cho nhiều DB | **chừa chỗ** (người dùng chọn) | Có thể chuyển Supabase/MySQL sau; chi phí thấp nếu làm từ đầu. |
| Thư viện kiểm SQL | `sqlglot` / SQLAlchemy / tự viết regex | **sqlglot** | SQLAlchemy chỉ kết nối và chạy SQL, không phân tích câu SQL; regex dễ lọt. `sqlglot` đọc được SQLite, PostgreSQL, MySQL. SQLAlchemy cân nhắc lại khi thật sự kết nối DB server, và khi đó chuyển cả `Ledger`. |
| Câu "nhiều nhất theo một chiều" | `gen_sql` / `qa_agent` + `query_summary` | **qa_agent** (quyết định của người viết spec) | SQL viết sẵn trong code, chắc chắn đúng; `gen_sql` chỉ nhận câu tool có sẵn không làm được. |
| Lấy schema cho `gen_sql` | resource MCP `ledger://report_schema` / tool đọc `report_schema` | **tool** (quyết định của người viết spec) | Dùng lại `make_caller` có sẵn; proposal ghi resource nhưng graph chưa đọc resource ở đâu. |

## 5. Thiết kế

### 5.1 Intent và đường đi

`agent/prompts/parse_intent.md`:

| Intent | Nghĩa mới |
| --- | --- |
| `truy_van_tong_hop` | Tổng chi, tra cứu bút toán, **và nhiều nhất/ít nhất theo một chiều (danh mục, tháng, nhà cung cấp) trong một khoảng thời gian** |
| `truy_van_tu_do` | So sánh giữa các kỳ, tỉ lệ/phần trăm, theo mặt hàng, nhiều điều kiện cùng lúc |

Graph: `route_intent` cho `truy_van_tu_do` → `gen_sql`; `UNSUPPORTED_INTENTS` rỗng. Thêm node `gen_sql`, `run_sql`; router `after_sql`:

```
parse_intent → gen_sql → run_sql ─┬─ ok → answer_report → reply
                  ↑               └─ lỗi SQL_* và sql_attempts < 3 ─┘
                                  └─ lỗi và hết lượt → reply (mẫu SQL_FAILED)
```

Cụm thời gian không đổi được vẫn hỏi lại như Phase 3 (không gọi `gen_sql`). Không có cụm thời gian thì tính trên toàn bộ sổ và câu trả lời nói rõ.

`AgentState` thêm: `sql: str | None`, `sql_explain: str | None`, `sql_attempts: int = 0`, `report: dict | None` (`columns`, `rows`, `truncated`, hoặc `error_code` + `error`), `sql_comment: str | None`.

### 5.2 `gen_sql`

- Structured output `SqlDraft(sql: str, explain: str)`, temperature 0, tên generation `gen-sql`.
- Prompt `agent/prompts/gen_sql.md` theo proposal A.11, gồm: loại SQL (`settings.report_dialect`), schema view (lấy từ tool `report_schema`, cache trong `Nodes`), khoảng ngày do code tính, câu hỏi trong thẻ `<question>` (là dữ liệu). Quy ước alias: tiếng Việt không dấu; **cột tiền kết thúc bằng `_dong`; cột tỉ lệ kết thúc bằng `_ti_le`, giá trị từ 0 đến 1** (để code định dạng tiền và phần trăm).
- Lần thử lại: đưa câu SQL cũ và thông báo lỗi (`<sql>`, `<error>`) cho model sửa đúng chỗ (khác repo mẫu: repo mẫu chỉ viết lại câu hỏi).

### 5.3 `ledger.run_report` và view báo cáo

View (tên cột tiếng Anh khớp bảng, theo Phụ lục B ngày 13/12; không có cột MST):

- `v_entries`: `id`, `entry_date`, `category`, `vendor`, `subtotal`, `vat_amount`, `total_amount`.
- `v_invoice_items`: `entry_id`, `entry_date`, `category`, `vendor`, `description`, `quantity`, `unit_price`, `amount`, `vat_rate`.

Ghi chú nghĩa cột giữ trong code (`COLUMN_NOTES`), tool `report_schema()` trả văn bản schema của các view cho phép (như `get_database_schema` của repo mẫu nhưng chỉ view).

`run_report(sql: str) -> {"columns", "rows" (≤ 200), "truncated"}`. Bốn lớp chặn độc lập:

1. **Prompt** chỉ nêu view.
2. **`check_report_sql(sql, dialect)`** (thuần, trong `core/`): `sqlglot` đọc theo dialect; đúng một câu, là `SELECT`/`UNION`; không có nút ghi/DDL ở bất kỳ đâu (cả trong CTE); mọi bảng được dùng (trừ tên CTE) thuộc `ALLOWED_VIEWS`; ép `LIMIT 201` bằng cách bọc câu.
3. **Kết nối chỉ đọc** `open_report_connection(settings)`: SQLite mở `mode=ro` + `set_authorizer` chỉ cho đọc view cho phép và bảng gốc khi đọc qua view.
4. **Ngắt sau 3 giây** (`set_progress_handler` với SQLite).

Mã lỗi: `SQL_PARSE`, `SQL_REJECTED`, `SQL_ERROR`, `SQL_TIMEOUT`, `REPORT_DB_UNSUPPORTED`; thêm vào bảng thông báo lỗi của `Nodes._render`, không vào `RETRYABLE` (lỗi quay về `gen_sql`, không phải `RetryPolicy`). Thông báo lỗi không lặp lại dữ liệu sổ.

### 5.4 Chừa chỗ cho nhiều loại DB

- `Settings.report_dialect: str = "sqlite"` (giá trị `sqlglot` hiểu: `sqlite`, `postgres`, `mysql`).
- `check_report_sql` nhận dialect; test chạy với `sqlite` và `postgres`.
- `open_report_connection(settings)`: chỉ cài SQLite; dialect khác → `DomainError("REPORT_DB_UNSUPPORTED")`. Ghi chú trong code: bản Postgres/MySQL dùng tài khoản DB chỉ có `SELECT` trên view, `default_transaction_read_only`/`statement_timeout` (Postgres) hoặc `max_execution_time` (MySQL) thay cho `set_authorizer`.
- Prompt `gen_sql` nêu loại SQL theo cấu hình.

### 5.5 Câu trả lời

Cách trả lời chọn theo số dòng kết quả (`ANSWER_MAX_ROWS = 3`, tạm, chỉnh sau `smoke_qa`). Node `answer_report` (một lượt LLM, tên generation `answer-report`) nhận câu hỏi, `sql_explain` và bảng (≤ 20 dòng).

**Kết quả 1–3 dòng: câu trả lời bằng chữ, có số chép từ bảng.**

```
<1–3 câu trả lời trực tiếp câu hỏi, số chép từ bảng>
Truy vấn: <sql_explain>
```

- Prompt: trả lời trực tiếp câu hỏi; chỉ dùng số có trong bảng, viết theo định dạng code đưa sẵn (tiền `1.250.000 ₫`, tỉ lệ đã đổi ra phần trăm); không tự tính số mới (chênh lệch, tổng, trung bình); không markdown.
- Bảng đưa cho LLM đã được code định dạng sẵn: cột `_dong` → `1.250.000 ₫`; cột tỉ lệ (alias kết thúc `_ti_le`, giá trị 0–1) → `23,5%`.
- Kiểm bằng hàm thuần mới `numbers_match_table(text, cells, question) -> bool`: mọi số trong câu trả lời (tiền, phần trăm, thập phân, số nhỏ) phải khớp đúng một ô của bảng theo giá trị (tiền khớp tuyệt đối; "23,5%" khớp ô tỉ lệ 0,235 làm tròn 1 chữ số; "1,25 triệu" khớp 1.250.000), hoặc xuất hiện trong câu hỏi ("quý 3", "năm 2026"). Sai một số → **bỏ câu chữ, in bảng** (outcome `warn:ANSWER_DROPPED`). Không in bảng kèm khi câu chữ đạt.

**Kết quả hơn 3 dòng: nhận xét bằng lời + bảng.**

```
<câu nhận xét 1–2 câu, nếu có>
<bảng: tối đa 20 dòng; cột _dong in dạng 1.250.000 ₫; cột _ti_le in dạng 23,5%; còn nữa thì "… còn N dòng">
Truy vấn: <sql_explain>
```

- Prompt: 1–2 câu nêu điều đáng chú ý **bằng lời, không viết số** ("quý 3 cao hơn quý 2, chủ yếu do thuê mặt bằng"); số đã có trong bảng; không markdown.
- Kiểm bằng hàm thuần mới `comment_has_numbers(comment, question) -> bool`: câu nhận xét có chữ số nào (tiền, phần trăm, số thập phân, số nhỏ, kể cả "12 triệu") mà dãy số đó không xuất hiện trong câu hỏi → **bỏ câu nhận xét**, chỉ in bảng (outcome `warn:COMMENT_DROPPED`).

**Chung:** LLM lỗi hoặc hết lượt (429) ở `answer_report` → in bảng (không nhận xét). Hai hàm kiểm đều không dùng `check_reply` của `qa_agent`.
- Kết quả rỗng: "Không có dữ liệu khớp câu hỏi." + dòng Truy vấn; không gọi LLM nhận xét.
- Hết 3 lần: "Chưa trả lời được câu này bằng truy vấn tự do (đã thử 3 lần). Thử hỏi gọn hơn." (outcome `error:SQL_FAILED`).
- Câu SQL đầy đủ không in trong khung chat; có trong trace Langfuse và log.
- Khung chat: `tools_used` hiện `run_report`; dòng phụ như Phase 3.

### 5.6 Sửa prompt `qa_agent` (từ kết quả `smoke_qa` 14/12)

- Hỏi nhiều nhất/ít nhất: gọi `query_summary` với `group_by` phù hợp; `rows` đã xếp giảm dần theo `total_amount`, lấy dòng đầu (ít nhất: dòng cuối).
- `search_rules`: câu tra là khái niệm quy định ("nội dung bắt buộc trên hóa đơn"), không kèm tên mặt hàng hay danh mục; chỉ gọi tool cần cho câu hỏi.
- Không dùng markdown (`**`, `#`, bảng); gạch đầu dòng `-` được.

## 6. Xử lý lỗi

| Tình huống | Kết quả |
| --- | --- |
| SQL không đọc được / bị từ chối / lỗi khi chạy | Quay lại `gen_sql` kèm lỗi; hết 3 lần → mẫu `SQL_FAILED` |
| Quá 3 giây | `SQL_TIMEOUT` → `gen_sql` sửa (thu hẹp) như lỗi khác |
| Hơn 200 dòng | Trả 200 dòng, `truncated`; bảng in 20 dòng + "… còn N dòng" |
| LLM lỗi ở `gen_sql` | Như Phase 3: lỗi lượt, khung chat vẫn chạy; 429 → thông báo hết lượt |
| LLM lỗi ở `answer_report` | In bảng, không nhận xét |
| `report_dialect` không phải `sqlite` | `REPORT_DB_UNSUPPORTED` khi mở kết nối |

## 7. Kiểm thử

- **`check_report_sql` (thuần, nhiều ca tấn công):** chấp nhận `SELECT` trên view, `UNION`, CTE đọc view, hàm `strftime`/`sum`; từ chối: hai câu nối `;`, `DELETE`/`UPDATE`/`INSERT`/`DROP`/`ATTACH`/`PRAGMA`, CTE chứa lệnh ghi, đọc thẳng `entries`/`invoices`/`sqlite_master`, subquery đọc bảng gốc, tên view viết hoa/trong ngoặc kép. Mỗi ca chạy với dialect `sqlite` và `postgres` (cú pháp hợp lệ của dialect đó).
- **`run_report` qua `ledger-mcp` thật trên DB tạm:** kết quả đúng; LIMIT bị ép (≥ 201 dòng → `truncated`); câu đệ quy chạy mãi → `SQL_TIMEOUT` trong ~3 giây; `set_authorizer` chặn được câu đọc bảng gốc nếu lớp 2 bị tắt (gọi thẳng hàm kết nối với câu chưa kiểm); file sổ không đổi sau mọi ca (so sha256).
- **`numbers_match_table`:** số chép đúng ô → đạt; "1,25 triệu" khớp 1.250.000; "23,5%" khớp 0,235; số tự tính (chênh lệch) → không đạt; một số sai trong nhiều số → không đạt; "quý 3" trong câu hỏi → đạt.
- **`comment_has_numbers`:** câu chỉ có lời → giữ; có "12 triệu", "23,5%", "3 nhà cung cấp", "1.250.000" → bỏ; số có trong câu hỏi ("quý 3", "tháng 11", "năm 2026") → giữ.
- **Graph với LLM giả:** câu tự do 1 dòng → câu chữ đạt kiểm, không in bảng; câu chữ có số sai → in bảng; câu tự do 5 dòng → nhận xét + bảng; SQL lỗi rồi sửa được ở lần 2 (lần 2 nhận được SQL cũ và lỗi); 3 lần lỗi → `SQL_FAILED`; kết quả rỗng; nhận xét có số → bị bỏ; nhận xét lỗi LLM → chỉ bảng; `truy_van_tong_hop` vẫn đi `qa_agent`.
- **Định dạng bảng:** cột `_dong` in tiền; cột `_ti_le` in phần trăm; số dòng > 20; giá trị `None`; ngưỡng 3 dòng (3 dòng → chữ, 4 dòng → bảng).
- **Checkpoint** với state có `report`.
- **`smoke_qa`:** thêm ≥ 5 câu `truy_van_tu_do` (so sánh kỳ, mặt hàng, tỉ lệ, nhiều điều kiện, câu "nhiều nhất" phải đi `query_summary`) có `expected_sql`; chạy tay với LLM thật.
- Toàn bộ suite xanh.

## 8. Để người dựng quyết định

- Cách viết test kiểm lớp `set_authorizer` độc lập với lớp `sqlglot`.
- Bố cục chữ của bảng trong terminal (căn cột), miễn đủ thông tin ở 5.5.
- Có thêm view tổng theo tháng (`v_monthly_by_category` trong proposal) hay không; mặc định không.
- Phiên bản `sqlglot` (bản mới nhất lúc làm, cố định).

## 9. Cập nhật proposal

Sửa `.md` và `.docx` (tại chỗ, giữ style), ghi Phụ lục B:

- 4.1 và A.10: nghĩa mới của `truy_van_tong_hop` (thêm nhiều nhất/ít nhất theo một chiều) và `truy_van_tu_do`.
- A.11: câu trả lời nhánh SQL theo số dòng: 1–3 dòng là câu chữ có số chép từ bảng, code kiểm khớp từng ô; nhiều hơn là nhận xét bằng lời không số + bảng do code in (thay "template, số liệu không qua LLM"); view tên cột tiếng Anh, không cột MST; `report_schema` là tool; bỏ `tenant_id`.
- A.3: `run_report(sql)`, `report_schema()`; `report_dialect`.
- Mục 9: dòng 3b ghi đã làm; mục 6: thêm `sqlglot` vào bảng công nghệ.

## 10. Xong khi

1. Trong `agent.chat --demo` với LLM thật: trả lời đúng (số trong câu chữ hoặc bảng khớp `expected_sql`; nhận xét có hay bị bỏ đều được) một câu so sánh giữa kỳ, một câu theo mặt hàng, một câu tỉ lệ; câu "danh mục nào chi nhiều nhất" đi `query_summary` và đúng.
2. Các ca tấn công ở mục 7 bị từ chối; sổ không đổi.
3. `smoke_qa` chạy hết bộ câu (cũ + mới); ghi lại tỉ lệ đúng tool và khớp số.
4. Toàn bộ pytest xanh; proposal md + docx cập nhật.

Làm trên nhánh mới `phase3b-free-sql`, tách từ `main` sau khi gộp `phase3-query-trace` (hoặc tách từ `phase3-query-trace` nếu chưa gộp).
