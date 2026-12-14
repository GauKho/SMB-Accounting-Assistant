# Phase 3 (hỏi đáp, khung chat, Langfuse, sổ demo): implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Người dùng gõ câu hỏi trong khung chat `python -m agent.chat` và nhận câu trả lời của agent thật (LLM thật, MCP thật) về số liệu sổ và quy định; mỗi lượt có trace trên Langfuse Cloud đã che MST; thử lưu file qua Supabase.

**Architecture:**
- `core/periods.py` đổi cụm thời gian ra ngày (thuần); `core/ledger.py` thêm `query_summary`, sửa `list_entries`.
- `agent/qa.py` bọc `create_agent` (ReAct, chỉ tool đọc) và kiểm câu trả lời; graph 2a thêm node `qa_agent`.
- `agent/session.py` gom phần mở server/checkpointer/graph và chạy một lượt; `agent/cli.py` và `agent/chat.py` đều dùng nó. Tracing Langfuse (đã có trong `agent/cli.py` từ `e51f271`) chuyển vào đây.

**Tech Stack:** Python 3.11, LangGraph 1.3, LangChain 1.5 (`create_agent`, `ModelCallLimitMiddleware`), langchain-mcp-adapters 0.3, SQLite, Langfuse Cloud (SDK `langfuse==5.3.0`), supabase-py.

**Spec:** `docs/superpowers/specs/2026-12-14-phase3-query-trace-design.md`

## Global Constraints

- Mọi câu trả lời cho người dùng bằng tiếng Việt. Lệnh chạy: `.\.venv\Scripts\python` (không dùng Python hệ thống). Test async cần `pytestmark = pytest.mark.asyncio`.
- `core/` không import MCP/LangGraph/LangChain/langfuse/supabase ở đầu module.
- Test không gọi LLM thật và không cần mạng; test cần Langfuse hoặc `data/rag` thì skip có lý do khi thiếu.
- Tiền là số nguyên đồng; ngày là chuỗi ISO `YYYY-MM-DD`.
- `CheckResult.detail`, log và trace không chứa dãy số MST/SĐT.
- Chỉ hóa đơn giả (MST bắt đầu "99") được gửi tới LLM ngoài, Supabase.
- Không commit `.env`, `data/`, `backups/`, `docker/langfuse/.env`.
- **Commit:** người dùng tự commit. Mỗi bước "Commit" trong plan nghĩa là: dừng việc ghi file của task, gửi người dùng lệnh `git add`/`git commit` (có dòng `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`), chờ họ chạy xong rồi mới sang task sau (cách này đang chờ người dùng xác nhận lại, xem ledger). Merge, push: hỏi người dùng.
- Proposal sửa cả `.md` lẫn `.docx` (python-docx sửa tại chỗ, giữ style), ghi Phụ lục B.
- Tên API của thư viện (đã kiểm 14/12: `create_agent(model, tools, system_prompt=, middleware=)`, `ModelCallLimitMiddleware(run_limit=, exit_behavior="error")` ném `ModelCallLimitExceededError`, `BaseTool.handle_tool_error`, `GenericFakeChatModel` **không** có `bind_tools`; supabase storage3 2.34) phải kiểm với bản đã cài trước khi dùng; khác plan thì ghi ruling.

## Review Focus

1. Số tiền trong câu trả lời viết khác dạng kết quả tool (`1.250.000 ₫`, `1250000`, `1,250,000`) không được bị báo "không có nguồn"; viết dạng "1,25 triệu" thì có cảnh báo là chấp nhận được (Task 4 có test).
2. Endpoint LLM trả lời thẳng không gọi tool mà có số tiền → phải có cảnh báo, không được trôi qua (Task 4 có test).
3. Tên nhà cung cấp chứa `%` hoặc `_` không được thành ký tự đại diện SQL (Task 2 có test).
4. Khung chat: dòng trống bị bỏ qua; `/file` với đường dẫn có dấu cách (đặt trong ngoặc kép); lỗi một lượt không thoát vòng lặp (Task 5 có test).
5. Lượt dừng chờ duyệt rồi được resume sau khi state có trường mới (`periods`): checkpoint phải đọc lại được, tức `DateRange` có trong `STATE_TYPES` (Task 3 có test).

---

### Task 0: Tiền đề (không viết code sản phẩm)

- [ ] **Step 1:** Kiểm `git status`: `.git/MERGE_HEAD` không còn và `master` có commit merge của `phase2a-ledger-flow`. Nếu còn dở: **hỏi người dùng** chạy `git commit --no-edit`; không tự commit.
- [ ] **Step 2:** Gửi người dùng lệnh tạo nhánh và commit spec + plan:
```powershell
git checkout -b phase3-query-trace
git add docs/superpowers/specs/2026-12-14-phase3-query-trace-design.md docs/superpowers/plans/2026-12-14-phase3-query-trace.md
git commit -m "docs: spec + plan Phase 3" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
- [ ] **Step 3:** Chạy suite gốc: `.\.venv\Scripts\python -m pytest -q -p no:cacheprovider` → Expected: 253 passed. Ghi số vào ledger.

### Task 1: `core/periods.py`

**Files:** Create `core/periods.py`, `tests/test_periods.py`

**Interfaces:**
- Produces: `class DateRange(BaseModel): text: str; date_from: str; date_to: str` và `normalize_period(text: str, today: date) -> DateRange | None` (`text` giữ cụm gốc).

- [ ] **Step 1: Viết test** `tests/test_periods.py`, `TODAY = date(2026, 12, 14)` (thứ Hai). Tham số hóa, mỗi ca `(cụm, date_from, date_to)`:

```python
CASES = [
    ("hôm nay", "2026-12-14", "2026-12-14"), ("hom qua", "2026-12-13", "2026-12-13"),
    ("tuần này", "2026-12-14", "2026-12-20"), ("tuần trước", "2026-12-07", "2026-12-13"),
    ("tháng này", "2026-12-01", "2026-12-31"), ("Tháng trước", "2026-11-01", "2026-11-30"),
    ("tháng 3", "2026-03-01", "2026-03-31"), ("tháng 2/2028", "2028-02-01", "2028-02-29"),
    ("tháng 11 năm 2025", "2025-11-01", "2025-11-30"),
    ("quý này", "2026-10-01", "2026-12-31"), ("quý trước", "2026-07-01", "2026-09-30"),
    ("quý 3", "2026-07-01", "2026-09-30"), ("quy 1/2027", "2027-01-01", "2027-03-31"),
    ("năm nay", "2026-01-01", "2026-12-31"), ("năm ngoái", "2025-01-01", "2025-12-31"),
    ("năm trước", "2025-01-01", "2025-12-31"), ("năm 2024", "2024-01-01", "2024-12-31"),
    ("7 ngày qua", "2026-12-08", "2026-12-14"), ("30 ngày gần đây", "2026-11-15", "2026-12-14"),
    ("từ 01/11 đến 15/11", "2026-11-01", "2026-11-15"),
    ("từ 20/12/2025 đến 05/01/2026", "2025-12-20", "2026-01-05"),
]
```
Thêm: `test_month_without_year_after_current_month_means_last_year` (today `2027-03-10`, "tháng 12" → `2026-12-01..2026-12-31`); `test_last_month_in_january` (today `2027-01-05`, "tháng trước" → `2026-12-01..2026-12-31`); `test_last_quarter_in_q1` (today `2027-02-01`, "quý trước" → `2026-10-01..2026-12-31`); `test_unknown_returns_none` cho `"dạo này"`, `"tháng 13"`, `"quý 5"`, `"từ 15/11 đến 01/11"`; `test_text_is_kept` (`.text == "Tháng trước"`).

- [ ] **Step 2:** `.\.venv\Scripts\python -m pytest tests/test_periods.py -q -p no:cacheprovider` → Expected: FAIL (ModuleNotFoundError `core.periods`).
- [ ] **Step 3:** Viết `core/periods.py`. So khớp trên chuỗi đã bỏ dấu, chữ thường (`core.rag.normalize_text` nếu nó bỏ dấu; không thì `unicodedata`, đổi `đ`→`d`). Tuần tính thứ Hai → Chủ nhật.
- [ ] **Step 4:** Chạy lại → Expected: PASS.
- [ ] **Step 5: Commit** `core/periods.py tests/test_periods.py`: `feat(periods): Vietnamese period phrases to date ranges`.

### Task 2: `query_summary` và `list_entries` cho tra cứu

**Files:** Modify `core/ledger.py` (`list_entries` ~254-300, thêm `query_summary`), `servers/ledger.py`, `agent/nodes.py:104,211` (người gọi `list_entries`); Test `tests/test_ledger.py`, `tests/test_ledger_server.py`, `tests/test_graph.py` (`FakeTools`).

**Interfaces:**
- Produces:
  - `Ledger.query_summary(*, date_from: str|None=None, date_to: str|None=None, category: str|None=None, group_by: str="none") -> dict` trả `{"rows": [{"key", "count", "subtotal", "vat_amount", "total_amount"}], "date_from", "date_to"}`; tool MCP `query_summary` cùng tham số.
  - `Ledger.list_entries(...)` đổi kiểu trả về thành `{"entries": list[dict], "total": int}` (`check_duplicate` không lọc theo vendor nên khớp một phần không ảnh hưởng nó). Tool MCP cùng kiểu trả về.
  - Lỗi mới: `BAD_GROUP_BY`; dùng lại `BAD_RANGE`, `BAD_CATEGORY`.

- [ ] **Step 1: Viết test** trong `tests/test_ledger.py` (dùng `_ledger`, `_valid_invoice` sẵn có; tạo 3 bút toán: 2 bút toán `van_chuyen` tháng 11/2026 với vendor "Công ty TNHH Vận Tải ABC" và "Cty XYZ", 1 bút toán `dien_nuoc` tháng 12/2026):
  - `test_query_summary_none_totals_all`: `group_by="none"` → 1 dòng, `count == 3`, `total_amount` bằng tổng tính tay.
  - `test_query_summary_group_by_category_month_vendor`: mỗi `group_by` cho đúng khóa (`"van_chuyen"`, `"2026-11"`, tên vendor) và tổng.
  - `test_query_summary_filters_dates_and_category`: lọc `2026-11-01..2026-11-30` + `category="van_chuyen"` → `count == 2`.
  - `test_query_summary_empty_ledger_returns_no_rows`: `rows == []`.
  - `test_query_summary_errors`: `date_from > date_to` → `BAD_RANGE`; `"2026-13-01"` → `BAD_RANGE`; `group_by="tuan"` → `BAD_GROUP_BY`; `category="khong_co"` → `BAD_CATEGORY`.
  - `test_list_entries_vendor_partial_case_insensitive`: `vendor="abc"` → 1 bút toán.
  - `test_list_entries_vendor_wildcards_are_literal` (Review Focus 3): `vendor="%"` và `vendor="_"` → `entries == []`.
  - `test_list_entries_invoice_number_ignores_leading_zeros`: ghi số `"0000123"`, tìm `"123"` → 1 bút toán; tìm `"0123"` → 1.
  - `test_list_entries_negative_or_zero_limit_rejected`: `limit=0` và `limit=-1` → `BAD_RANGE`.
  - `test_list_entries_total_counts_before_limit`: 3 bút toán, `limit=1` → `len(entries) == 1`, `total == 3`.
  - `test_add_entry_duplicate_ignores_leading_zeros`: đã ghi số `"0000123"`, `add_entry` cùng MST + ký hiệu với số `"123"` → `DUPLICATE_INVOICE` (cùng quy tắc với `list_entries`, vì PDF và XML của cùng hóa đơn có thể khác số 0 đầu; `check_duplicate` đi qua `list_entries` nên tự theo).
  - Sửa các test `list_entries` cũ trong `tests/test_ledger.py` (dòng ~197-226) đọc `["entries"]`.
  - Server: `tests/test_ledger_server.py` thêm `test_query_summary_tool_contract` (gọi qua stdio, `group_by="category"`, kiểm `rows`) và sửa các test `list_entries` theo kiểu trả về mới.
- [ ] **Step 2:** Chạy `tests/test_ledger.py tests/test_ledger_server.py` → Expected: FAIL (`query_summary` không có; kiểu trả về cũ).
- [ ] **Step 3:** Viết code:
  - `query_summary`: SQL có tham số; `month` = `strftime('%Y-%m', e.entry_date)`; `vendor` = `e.vendor`; `none` → `key = None`. Kiểm ngày bằng `_iso` sẵn có.
  - `list_entries`: vendor `LIKE :v ESCAPE '\'` với `%`, `_`, `\` trong giá trị được escape, so `lower()` hai bên; số hóa đơn so `ltrim(i.invoice_number, '0') = ltrim(:n, '0')`, áp dụng cả câu SQL kiểm trùng trong `add_entry`; `limit < 1` → `BAD_RANGE`; `total` bằng `SELECT COUNT(*)` cùng điều kiện.
  - `agent/nodes.py` dòng 104 và 211 đọc `result["entries"]`; `FakeTools` trong `tests/test_graph.py` không đổi (gọi thẳng `Ledger`).
  - `servers/ledger.py`: tool `query_summary` có `@tool_log`, docstring tiếng Anh ngắn nêu giá trị `group_by` cho phép (LLM đọc docstring này).
- [ ] **Step 4:** Chạy `tests/test_ledger.py tests/test_ledger_server.py tests/test_graph.py tests/test_cli_e2e.py` → Expected: PASS.
- [ ] **Step 5: Commit** `core/ledger.py servers/ledger.py agent/nodes.py tests/test_ledger.py tests/test_ledger_server.py`: `feat(ledger): query_summary; list_entries partial vendor, leading zeros, total`.

### Task 3: Intent hỏi đáp, khoảng ngày, câu hỏi lại giữ câu gốc

**Files:** Modify `agent/state.py`, `agent/nodes.py` (`parse_intent`, `route_intent`, `clarify`, `_outcome`/`_render`), `agent/graph.py` (`STATE_TYPES`), `agent/prompts/parse_intent.md`, `tests/fake_brain.py` nếu cần; Test `tests/test_graph.py`.

**Interfaces:**
- Consumes: `normalize_period`, `DateRange` (Task 1).
- Produces:
  - `AgentState` thêm `periods: list[DateRange] = []`, `unknown_period: str | None = None`, `tools_used: list[str] = []`.
  - `QA_INTENTS = frozenset({"truy_van_tong_hop", "hoi_quy_dinh"})` trong `agent/nodes.py`; `UNSUPPORTED_INTENTS = frozenset({"truy_van_tu_do"})`.
  - `route_intent` trả `"qa_agent"` cho `QA_INTENTS`. Task này thêm node `qa_agent` tạm trả `{"outcome": "error:QA_UNAVAILABLE"}`; Task 4 thay thân.
  - `Nodes.__init__(self, call, brain, settings, qa=None, today=None)`; `today: Callable[[], date]` mặc định là ngày hiện tại giờ `Asia/Ho_Chi_Minh`.

- [ ] **Step 1: Viết test** trong `tests/test_graph.py`:
  - `test_question_periods_are_normalized_by_code`: `ParsedCommand(intent="truy_van_tong_hop", slots={"period_texts": ["tháng trước"]}, confidence=0.95)`, `today = 2026-12-14` → state `periods == [DateRange(text="tháng trước", date_from="2026-11-01", date_to="2026-11-30")]`.
  - `test_unknown_period_asks_without_llm_answer`: `period_texts=["dạo này"]` → `reply` chứa `"Tôi chưa hiểu khoảng thời gian 'dạo này'"`, node `qa_agent` không chạy.
  - `test_free_query_is_unsupported_until_3b`: intent `truy_van_tu_do` → `reply == "Câu hỏi so sánh/xếp hạng chưa hỗ trợ (Phase 3b)."`.
  - `test_clarify_answer_keeps_original_text`: lệnh mơ hồ rồi resume `{"text": "số liệu"}` → `FakeBrain` nhận ở lần gọi thứ hai đúng chuỗi `"<câu gốc>\n(Người dùng nói thêm: số liệu)"` (cho `FakeBrain` ghi lại các `text` đã nhận).
  - `test_clarify_question_for_qa_intent`: intent `hoi_quy_dinh` với `confidence=0.3` → câu hỏi lại `"Bạn muốn hỏi số liệu trong sổ hay hỏi quy định?"`.
  - `test_checkpoint_with_periods_resumes` (Review Focus 5): dùng `AsyncSqliteSaver` trên file tạm (không phải `InMemorySaver`), lượt hỏi đáp có `periods` dừng ở clarify, đọc lại state bằng `app.aget_state` → `periods` còn nguyên kiểu `DateRange`.
- [ ] **Step 2:** Chạy `tests/test_graph.py` → Expected: các test mới FAIL.
- [ ] **Step 3:** Viết code: `parse_intent` tính `periods` từ `command.slots.get("period_texts", [])`, cụm nào `None` thì đặt `unknown_period`; `route_intent`: `unknown_period` và intent thuộc `QA_INTENTS` → `"reply"` (outcome `need_period`); `clarify` ghép câu gốc; `STATE_TYPES` thêm `("core.periods", "DateRange")`; prompt `parse_intent.md` đổi nghĩa intent theo spec 5.1 và thêm slot `period_texts` (chép nguyên cụm, không đổi ra ngày). Cập nhật test 2a về clarify nếu nó khẳng định `text` bị thay.
- [ ] **Step 4:** Chạy `tests/test_graph.py tests/test_cli_e2e.py` → Expected: PASS.
- [ ] **Step 5: Commit** các file trên: `feat(agent): QA intents route, periods by code, clarify keeps the question`.

### Task 4: `qa_agent`

**Files:** Create `agent/qa.py`, `agent/prompts/qa_agent.md`, `tests/fake_chat.py`, `tests/test_qa_agent.py`; Modify `agent/nodes.py` (thân `qa_agent`, `reply` giữ `s.reply` cho hỏi đáp), `agent/graph.py` (`build_graph(..., qa=None)`), `agent/mcp_client.py` (`qa_tools`).

**Interfaces:**
- Consumes: `DateRange` (Task 1); tool `query_summary`, `list_entries`, `list_categories` (Task 2), `search_rules` (có sẵn).
- Produces:
  - `READ_TOOL_NAMES = frozenset({"query_summary", "list_entries", "list_categories", "search_rules"})` và `qa_tools(tools: dict[str, BaseTool]) -> list[BaseTool]` trong `agent/mcp_client.py`: bản sao các tool đọc với `handle_tool_error=True` (lỗi thành nội dung `ToolMessage` cho LLM đọc).
  - Trong `agent/qa.py`:
    - `class QAResult(BaseModel): reply: str; tools_used: list[str]; outcome: str | None`
    - `class QA(Protocol): async def answer(self, question: str, periods: list[DateRange], config: dict | None = None) -> QAResult`
    - `class AgentQA` (bản thật): `__init__(self, model: BaseChatModel, tools: list[BaseTool], max_model_calls: int = 6)`; model thật là `ChatOpenAI(..., name="answer-question")`; dựng `create_agent(model, tools, system_prompt=<qa_agent.md>, middleware=[ModelCallLimitMiddleware(run_limit=max_model_calls, exit_behavior="error")])`.
    - `check_reply(reply: str, tool_outputs: list[str], rules_called: bool) -> tuple[str, str | None]` (thuần): trả câu trả lời (có thể nối cảnh báo) và outcome `warn:UNSOURCED_NUMBER` / `warn:NO_CITATION` / `None`.
  - `build_graph(tools, brain, settings, checkpointer, qa: QA | None = None)`; `Nodes.qa_agent(self, s, config)` truyền `config` cho `qa.answer` để trace lồng nhau.
  - `tests/fake_chat.py`: `ScriptedChatModel(BaseChatModel)` nhận danh sách `AIMessage` (có hoặc không `tool_calls`), trả lần lượt; `bind_tools` trả chính nó.

- [ ] **Step 1: Viết test thuần** `tests/test_qa_agent.py`:
  - `test_check_reply_accepts_numbers_in_tool_output` (Review Focus 1): tool output `{"total_amount": 1250000}`; reply chứa `"1.250.000 ₫"`, `"1250000"`, `"1,250,000"` → outcome `None`, reply không đổi.
  - `test_check_reply_flags_invented_number`: reply `"Tổng 9.999.000 ₫"` → outcome `"warn:UNSOURCED_NUMBER"`, reply kết thúc bằng `"⚠ Số liệu 9.999.000 không có trong kết quả tra sổ, hãy kiểm lại."`.
  - `test_check_reply_ignores_small_numbers_and_years`: `"Điều 10, năm 2026, 3 bút toán"` không có trong output → outcome `None` (chỉ xét số có ≥ 4 chữ số và không phải năm 1900–2100 đứng một mình; số hiệu văn bản như `254/2026` cũng bỏ qua).
  - `test_check_reply_requires_citation_when_rules_called`: `rules_called=True`, output có `"van_ban": "Nghị định 254/2026/NĐ-CP", "dieu": "Điều 10"`, reply không nhắc → `"warn:NO_CITATION"` và dòng `"⚠ Câu trả lời chưa trích Điều/Khoản."`; reply có `"Điều 10"` và `"254/2026"` → `None`.
- [ ] **Step 2: Viết test graph** (cùng file), `ledger-mcp` thật qua `open_tools(stack, ["ledger"], settings)` trên DB tạm đã ghi 2 bút toán; `search_rules` là `StructuredTool` giả trả 1 kết quả cố định; LLM là `ScriptedChatModel`:
  - `test_qa_summary_calls_tool_and_answers`: kịch bản gọi `query_summary(date_from="2026-11-01", date_to="2026-11-30", group_by="none")` rồi trả lời có đúng tổng → `reply` là câu của model, `tools_used == ["query_summary"]`, outcome `None`.
  - `test_qa_tool_error_goes_back_to_model`: kịch bản gọi `query_summary(group_by="tuan")`, model nhận `ToolMessage` chứa `"BAD_GROUP_BY"` (khẳng định trong tin nhắn model nhận ở lượt 2) rồi gọi lại đúng.
  - `test_qa_model_call_limit`: kịch bản gọi tool 7 lần (middleware ném `ModelCallLimitExceededError`) → `outcome == "error:QA_LIMIT"`, reply `"Chưa trả lời được câu này (agent dừng sau 6 bước). Thử hỏi gọn hơn."`.
  - `test_qa_llm_error`: model ném `httpx.ConnectError` (hoặc `openai.APIConnectionError`) → `outcome == "error:LLM_UNAVAILABLE"`, reply `"Chưa trả lời được câu này (LLM không phản hồi). Thử hỏi gọn hơn."`.
  - `test_qa_answer_without_tools_is_flagged` (Review Focus 2): model trả lời thẳng `"Tháng này chi 5.000.000 ₫"` → `warn:UNSOURCED_NUMBER`.
  - `test_qa_has_no_write_tools`: tên các tool `AgentQA` nhận ⊆ `READ_TOOL_NAMES`; `add_entry`, `update_entry` không có.
  - `test_qa_message_carries_periods`: tin nhắn người dùng model nhận chứa `<periods>` với `2026-11-01` và `<question>`.
  - Một test skip khi `data/rag` thiếu: `regulation-mcp` thật + kịch bản gọi `search_rules("thiếu MST người mua")` → `tools_used == ["search_rules"]`.
- [ ] **Step 3:** Chạy `tests/test_qa_agent.py` → Expected: FAIL (module `agent.qa` không có).
- [ ] **Step 4:** Viết code. `agent/prompts/qa_agent.md` theo proposal A.10 (mục `prompts/qa_agent.md`), sửa: tham số `date_from`/`date_to`; dùng `list_categories` để đổi tên danh mục; không tự cộng nhiều kết quả, cần tổng thì gọi `query_summary` với `group_by`; `<periods>` rỗng → nói rõ là tính trên toàn bộ sổ; tiền viết `1.250.000 ₫`. `tools_used` lấy từ `ToolMessage.name` theo thứ tự, không lặp. Node `reply` trả nguyên `s.reply` khi intent thuộc `QA_INTENTS` và `s.reply` đã có.
- [ ] **Step 5:** Chạy `tests/test_qa_agent.py tests/test_graph.py` → Expected: PASS (test `data/rag` có thể SKIP).
- [ ] **Step 6: Kiểm tay với LLM thật** (tiền đề của spec): thêm `check_multi_step_tools(llm)` vào `scripts/check_llm.py` (2 tool `add`, `mul`; câu "(2+3)*4"; đạt khi model gọi tool hai lượt rồi trả 20) và một test với model giả trong `tests/test_check_llm.py`. Chạy `.\.venv\Scripts\python -m scripts.check_llm`. Ghi kết quả vào ledger; **không đạt → dừng, báo người dùng** (A cần tool calling nhiều bước).
- [ ] **Step 7: Commit** các file trên: `feat(agent): qa_agent ReAct over read-only tools with reply checks`.

### Task 5: Phiên agent dùng chung và khung chat

**Files:** Create `agent/session.py`, `agent/chat.py`, `tests/test_chat.py`; Modify `agent/cli.py` (dùng `AgentSession`, giữ hành vi và thông báo cũ), `config.py` không đổi.

**Interfaces:**
- Consumes: `build_graph(..., qa=)`, `AgentQA`, `qa_tools` (Task 4).
- Produces:
  - `class TurnResult(BaseModel): thread_id: str; reply: str | None; pending: dict | None; outcome: str | None; tools_used: list[str]; ms: int; trace_url: str | None = None`
  - `class AgentSession` (async context manager): `__init__(self, settings: Settings, *, servers: list[str], brain: Brain | None = None, qa: QA | None = None)`; `async def start(self, text: str, file: Path | None = None, user: str = "cli") -> TurnResult`; `async def resume(self, thread_id: str, value: dict) -> TurnResult`; `async def pending(self, thread_id: str) -> dict | None`. Bản thật dựng `OpenAIBrain` và `AgentQA(ChatOpenAI(...), qa_tools(tools))` khi không truyền.
  - Tracing: `AgentSession` gọi `setup_tracing(settings)` một lần; mỗi `start`/`resume` tạo `CallbackHandler` mới trong `propagate_attributes(trace_name=..., session_id=thread_id, user_id=user)`, `run_name` = trace name, `flush()` sau mỗi lượt, điền `TurnResult.trace_url`. Bỏ hàm `invoke` lồng trong `agent/cli.py`.
  - Hàm kiểm file và `_parse_edits` chuyển sang `agent/session.py` (`check_upload(path, settings)`, `parse_edits(items)`), `agent/cli.py` import lại. `UsageError` ở `agent/session.py`.
  - `agent/chat.py`: `async def chat_loop(session: AgentSession, read_line: Callable[[], str], write: Callable[[str], None]) -> int` và `main()` với cờ `--demo`. `--demo` đặt `database_path=data/ledger_demo.db`, `checkpoint_path=data/checkpoints_demo.db`; DB demo chưa có → in `"Chưa có sổ demo. Chạy: .\.venv\Scripts\python -m scripts.seed_ledger"` và trả mã 2.
- [ ] **Step 1: Viết test** `tests/test_chat.py` với `AgentSession` thật trên `ledger`/`invoice` server thật (như `test_cli_e2e.py`), `FakeBrain` và QA giả trả `QAResult` cố định, `read_line` lấy từ danh sách:
  - `test_chat_question_then_quit`: `["tháng này chi bao nhiêu?", "/thoat"]` → in câu trả lời của QA giả và dòng phụ chứa tên tool; mã thoát 0.
  - `test_chat_file_then_approve_writes`: `['/file "<đường dẫn có dấu cách>/total_mismatch.xml" ghi hóa đơn này', "/approve", "/thoat"]` (chép fixture vào thư mục tạm có dấu cách — Review Focus 4) → DB có 1 bút toán.
  - `test_chat_pending_review_rejects_plain_text`: đang chờ duyệt, gõ câu thường → in `"Đang chờ duyệt: /approve, /reject, /edit hoặc /huy."`, không ghi gì.
  - `test_chat_huy_drops_pending`: `/huy` → lượt sau là lượt mới, DB không đổi.
  - `test_chat_clarify_answer`: `FakeBrain` trả lệnh mơ hồ rồi rõ → câu thường thứ hai là câu trả lời clarify.
  - `test_chat_blank_line_ignored_and_error_keeps_loop` (Review Focus 4): dòng `""` bỏ qua; một lượt mà QA giả ném lỗi → in thông báo lỗi, vòng lặp đọc tiếp dòng sau.
  - `test_chat_eof_exits`: `read_line` ném `EOFError` → mã 0.
  - `test_chat_demo_without_db_tells_seed_command`.
  - Các test `tests/test_cli_e2e.py` phải vẫn xanh (CLI giữ nguyên hành vi).
- [ ] **Step 2:** Chạy `tests/test_chat.py` → Expected: FAIL.
- [ ] **Step 3:** Viết code. `chat.main()` đặt `sys.stdin`/`sys.stdout` `reconfigure(encoding="utf-8")`; in `"Đang nạp model quy định..."` trước khi mở `regulation`; servers `["invoice", "ledger", "regulation"]`. Dòng phụ: `(<tool1>, <tool2> · <giây> s[ · <trace_url>])`, dấu phẩy thập phân. Server MCP chết (lỗi đóng kết nối stdio) → in `"Server đã dừng, mở lại khung chat."`, trả mã 1. Ctrl+C → thoát mã 0.
- [ ] **Step 4:** Chạy `tests/test_chat.py tests/test_cli_e2e.py` → Expected: PASS.
- [ ] **Step 5: Commit** các file trên: `feat(agent): AgentSession shared by cli and the chat loop`.

### Task 6: Sổ demo và `smoke_qa`

**Files:** Create `scripts/seed_ledger.py`, `scripts/smoke_qa.py`, `eval/qa_smoke.jsonl`, `tests/test_seed_and_smoke.py`.

**Interfaces:**
- Consumes: `Ledger.add_entry`, `parse_einvoice_xml`, `AgentSession` (Task 5).
- Produces: `seed(db: Path, invoices_dir: Path) -> dict` (`{"written", "skipped", "already"}`); `smoke_qa` đọc dòng JSON `{"id", "question", "expected_tools": [...], "expected_sql": "...?"}`; trong `expected_sql` các chỗ `:month_start`, `:month_end`, `:last_month_start`, `:last_month_end`, `:today` được thay theo hôm nay.

- [ ] **Step 1: Viết test**:
  - `test_seed_writes_only_ok_invoices_and_is_idempotent`: `invoices_dir` tạm chứa 3 hóa đơn (2 `fault="ok"`, 1 lỗi) sinh bằng `scripts.gen_invoices` (seed cố định) → lần 1 `written == 2`; lần 2 `written == 0`, `already == 2`; DB có đúng 2 bút toán với danh mục theo nhãn và `actor == "seed"` trong audit.
  - `test_seed_refuses_user_ledger`: `seed(Path("data/ledger.db"), ...)` → `SystemExit`/`ValueError` có thông báo, file không bị mở.
  - `test_smoke_file_shape`: mỗi dòng `eval/qa_smoke.jsonl` có `question`, `expected_tools` ⊆ `READ_TOOL_NAMES`; có ít nhất 10 câu phủ: tổng hợp có thời gian, tổng hợp theo danh mục, tra cứu theo nhà cung cấp, quy định, gộp số liệu + quy định, ngoài phạm vi, tự do (`expected_tools: []`).
  - `test_smoke_expected_sql_runs`: trên DB seed tạm, mỗi `expected_sql` chạy được sau khi thay tham số.
- [ ] **Step 2:** Chạy → Expected: FAIL.
- [ ] **Step 3:** Viết code. `seed_ledger` CLI: `--db` mặc định `data/ledger_demo.db`, `--src` mặc định `data/synth_invoices`; từ chối khi `--db` resolve trùng `Settings().database_path` hoặc tên `ledger.db`. `smoke_qa` CLI: `--questions eval/qa_smoke.jsonl`, chạy qua `AgentSession` với sổ demo; mỗi câu in câu hỏi, câu trả lời, tool đã gọi, `OK/THIẾU tool`, và với `expected_sql` thì in đáp án SQL (định dạng `1.250.000 ₫`) và `KHỚP/KHÔNG KHỚP` (đáp án có trong câu trả lời theo cách so số của `check_reply`); cuối in hai tỉ lệ.
- [ ] **Step 4:** Chạy test → PASS. Chạy thật: `.\.venv\Scripts\python -m scripts.seed_ledger` → Expected: in số đã ghi (khoảng 100). Ghi số vào ledger.
- [ ] **Step 5: Commit** `scripts/seed_ledger.py scripts/smoke_qa.py eval/qa_smoke.jsonl tests/test_seed_and_smoke.py`: `feat(scripts): demo ledger seeding and real-LLM QA smoke`.

### Task 7: Langfuse Cloud — hoàn thiện

Đã làm trước ở commit `e51f271` (người dùng đổi sang Langfuse Cloud ngày 14/12/2026, theo skill `langfuse`): `langfuse==5.3.0`; `Settings.langfuse_public_key/secret_key/base_url` (mặc định `https://us.cloud.langfuse.com`; public key là mã project); `observability.setup_tracing(settings) -> Langfuse | None` với hook `mask_otel_spans` chạy `redact_pii` lúc export; `mask_span_attributes`; tên generation `parse-intent`, `classify-category`; trace `ledger-turn`/`ledger-resume`, `session_id = thread_id`; `tests/test_tracing.py` (2 test). Không còn Docker local.

**Files:** Modify `agent/session.py` (Task 5 đã chuyển tracing vào đây), `agent/qa.py` (tên generation), `tests/test_tracing.py`.

- [ ] **Step 1: Viết test**:
  - `test_qa_generation_is_named`: `AgentQA` dựng `ChatOpenAI` với `name="answer-question"` (kiểm thuộc tính `name` của model truyền vào `create_agent`).
  - `test_session_trace_names`: `AgentSession` với tracer giả (đối tượng ghi lại `trace_name`, `session_id`) → lượt câu hỏi có `trace_name == "qa-turn"`, lượt ghi hóa đơn `"ledger-turn"`, resume `"ledger-resume"`; `session_id == thread_id`.
  - `test_trace_has_no_pii` (chỉ chạy khi `RUN_LANGFUSE_IT=1` và `.env` có khóa; mặc định SKIP vì cần mạng): chạy một lượt ghi hóa đơn giả có `seller_tax_id="0312345678"` và tên người mua chứa `"0901234567"` qua `AgentSession` (FakeBrain, server thật), `flush`, đọc mọi observation của trace qua `GET /api/public/v2/observations?traceId=...&fields=core,basic,io` (endpoint `/api/public/traces/{id}` đã bị Langfuse gỡ từ 16/11/2026) → không chứa hai dãy số đó; `sessionId == thread_id`.
- [ ] **Step 2:** Chạy → FAIL. **Step 3:** Viết code: trace name theo intent (`qa-turn` khi lượt đi qua `qa_agent`, quyết định sau `parse_intent` — đặt tên theo lệnh: có file → `ledger-turn`, không file → `qa-turn`; resume → `ledger-resume`).
- [ ] **Step 4:** Chạy test (test tích hợp SKIP) → PASS. Chạy tay `RUN_LANGFUSE_IT=1` → PASS. Hỏi một câu trong `agent.chat --demo`, đọc trace qua API v2: có generation `answer-question` cho từng vòng ReAct xen kẽ các `TOOL`, có tên model và token, không có MST. Ghi link trace vào ledger.
- [ ] **Step 5: Commit** các file trên: `feat(trace): qa turns traced, PII check against Langfuse Cloud`.

### Task 8: Supabase FileStore

**Files:** Modify `core/file_store.py`, `servers/invoice.py`, `agent/mcp_client.py` (`server_env`), `agent/session.py`; Create `scripts/smoke_supabase.py`; Test `tests/test_file_store.py`.

**Interfaces:**
- Produces: `SupabaseFileStore(client, bucket: str)` với `save(data, suffix) -> "supabase:<sha256><suffix>"`, `read(uri) -> bytes`; `make_file_store(settings) -> LocalFileStore | SupabaseFileStore` (tạo client `supabase.create_client` bên trong hàm). Lỗi client → `DomainError("FILE_STORE_ERROR", ...)`.

- [ ] **Step 1: Viết test** với client giả (dict trong bộ nhớ, cùng hình `client.storage.from_(bucket).upload(path, data)` / `.download(path)`):
  - `test_supabase_save_read_roundtrip`; `test_supabase_save_same_content_twice_ok` (client giả ném lỗi "Duplicate"/409 lần hai → vẫn trả cùng URI); `test_supabase_rejects_other_suffix`; `test_supabase_read_rejects_bad_uri` (`supabase:../x.xml`, `local:...`); `test_supabase_client_error_is_file_store_error`.
  - `test_make_file_store_picks_by_setting`: `file_store="local"` → `LocalFileStore`; `"supabase"` với `monkeypatch` thay `create_client` → `SupabaseFileStore`.
  - `test_server_env_passes_supabase_only_when_selected`: `server_env("invoice", s)` có `SUPABASE_KEY` chỉ khi `file_store == "supabase"`; `server_env("ledger", s)` không bao giờ có.
- [ ] **Step 2:** Chạy → FAIL. **Step 3:** Viết code; `servers/invoice.py` đọc qua `make_file_store`. **Step 4:** Chạy `tests/test_file_store.py tests/test_invoice_server.py` → PASS.
- [ ] **Step 5: Kiểm tay:** `.\.venv\Scripts\python -m scripts.smoke_supabase` (lưu `data/synth_invoices/xml/INV-0003.xml`, đọc lại so byte, chạy `extract_invoice` qua `invoice-mcp` với `FILE_STORE=supabase`). Bucket `invoices` chưa có → báo người dùng tạo bucket private trên Supabase (không tự tạo). Ghi kết quả vào ledger.
- [ ] **Step 6: Commit** các file trên: `feat(files): Supabase FileStore behind FILE_STORE`.

### Task 9: Proposal md + docx

**Files:** Modify `Proposal Trợ lý kế toán SMB bằng giọng nói + ảnh hóa đơn.md` và `.docx`.

- [ ] **Step 1:** Sao lưu hai file vào `backups/2026-12-14/proposal_truoc_phase3/`.
- [ ] **Step 2:** Sửa theo spec mục 9 (dòng Phase 3 tách 3/3b + khung chat; A.3 `query_summary` `date_from`/`date_to`/`group_by`, `list_entries` trả `entries` + `total`, khớp một phần vendor, bỏ số 0 đầu; A.1/A.10 `truy_van_tu_do` chưa hỗ trợ đến 3b, `list_categories` là tool đọc, kiểm câu trả lời bằng code; A.9 Langfuse Cloud, che MST bằng `mask_otel_spans` lúc export, score để Phase 4; mục 4.3 hoặc A.14 lưu ý dữ liệu sổ gửi LLM ngoài). Docx sửa tại chỗ bằng python-docx giữ style (dùng lại cách của script `nd254_proposal.py`); thêm các dòng Phụ lục B ngày 14/12/2026.
- [ ] **Step 3:** Kiểm đồng bộ md/docx (script so từng đoạn như lần trước) → Expected: 0 lệch.
- [ ] **Step 4: Commit** hai file proposal: `docs(proposal): Phase 3 split, qa_agent, Langfuse local, query tools`.

### Task 10: Kiểm cuối, review, merge

- [ ] **Step 1:** Suite đầy đủ `.\.venv\Scripts\python -m pytest -q -p no:cacheprovider` → Expected: tất cả PASS (test Langfuse/RAG có thể SKIP khi tắt). Ghi số.
- [ ] **Step 2:** `.\.venv\Scripts\python -m scripts.smoke_qa` với LLM thật trên sổ demo; ghi hai tỉ lệ (gọi đủ tool, khớp đáp án SQL) vào ledger (chưa có ngưỡng).
- [ ] **Step 3:** Review toàn nhánh bằng reviewer mới (model mạnh nhất có sẵn, không đắt hơn model phiên), kèm Review Focus và các `Ruling:`.
- [ ] **Step 4:** Đưa người dùng danh sách điều kiện "Xong khi" ở spec mục 10 để họ tự thử trong khung chat (`python -m agent.chat --demo`); **hỏi người dùng** trước khi merge vào `master`.
