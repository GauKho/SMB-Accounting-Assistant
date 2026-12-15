# Phase 5a — Giao diện web Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Giao diện trình duyệt (FastAPI backend + Streamlit, tab Chat và tab Sổ) chạy trên `AgentSession` có sẵn.

**Architecture:** `api.py` giữ một `AgentSession` mở trong lifespan, bọc `start`/`resume`/`pending` và hai tool đọc thành endpoint; một `asyncio.Lock` tuần tự hóa mọi lời gọi. `demo_ui.py` chỉ gọi HTTP bằng `requests`. Logic kiểm đầu vào (upload, câu trả lời duyệt, trường sửa) nằm ở `agent/session.py` để CLI, chat và API dùng chung.

**Tech Stack:** Python 3.11, FastAPI, uvicorn, Streamlit, requests, pytest (`fastapi.testclient.TestClient`).

**Spec:** `docs/superpowers/specs/2026-12-15-phase5a-web-ui-design.md`

## Global Constraints

- API chỉ bind `127.0.0.1`, cổng `8000`; không xác thực, không `TENANT`.
- Server MCP của API: `["invoice", "ledger", "regulation"]`; `--demo` dùng `data/ledger_demo.db` và `data/checkpoints_demo.db`, thiếu sổ demo thì in `DEMO_MISSING` và thoát mã 2.
- Upload: đuôi trong `ALLOWED_SUFFIXES` (`.xml .pdf .jpg .jpeg .png`), không quá `settings.max_file_mb` MB.
- `demo_ui.py` không import `agent.*`, `core.*`, `servers.*`; chỉ HTTP tới `API_URL` (env, mặc định `http://127.0.0.1:8000`).
- Ghim phiên bản mới trong `requirements.txt`: `fastapi==0.168.1`, `streamlit==1.68.0`, và ghim các gói đã cài mà API dùng: `uvicorn==0.56.0`, `python-multipart==0.0.34`, `requests==2.34.2`. Sau khi cài, `pip check` phải sạch; nếu không, hạ `fastapi`/`streamlit` tới bản gần nhất mà sạch.
- Thông điệp cho người dùng bằng tiếng Việt; comment/docstring code theo kiểu hiện có (tiếng Anh).
- `agent.cli`, `agent.chat` giữ nguyên hành vi; toàn bộ test hiện có vẫn xanh.

## Review Focus

- Gửi `/resume` hai lần cho cùng một lượt (bấm Duyệt hai lần): lần hai phải trả 409, không ghi trùng. → test ở Task 3.
- Lượt lỗi (LLM 429 hoặc exception) không làm hỏng các lượt sau: lượt tiếp theo vẫn chạy. → test ở Task 3.
- Sửa số tiền gõ sai (`"abc"`) ở thẻ duyệt: 400 với thông điệp, lượt vẫn đang chờ và còn duyệt được. → test ở Task 3.
- Sổ hơn 50 bút toán: tab Sổ thấy bút toán mới nhất. → test ở Task 1.
- Thẻ duyệt gửi lại trường không đổi, hoặc tiền đã định dạng `24.386.400`: chỉ trường đổi thật mới gửi đi. → test ở Task 4.

---

### Task 1: `list_entries(newest_first=...)`

**Files:**
- Modify: `core/ledger.py` (`Ledger.list_entries`, ~dòng 256–295)
- Modify: `servers/ledger.py` (tool `list_entries`, ~dòng 58–78)
- Test: `tests/test_ledger.py`, `tests/test_ledger_server.py`

**Interfaces:**
- Produces: `Ledger.list_entries(..., limit: int = 20, newest_first: bool = False) -> dict`; tool MCP `list_entries(..., limit=20, newest_first=False)`. `True` → `ORDER BY e.id DESC`; mặc định không đổi.

- [ ] **Step 1: Write the failing test** (`tests/test_ledger.py`, dùng `_ledger`, `_valid_invoice` sẵn có)

```python
def test_list_entries_newest_first_beyond_limit(tmp_path):
    ledger = _ledger(tmp_path)
    for i in range(3):
        ledger.add_entry(_valid_invoice(f"N{i:03}", "S1"), "dien_nuoc", f"k-{i}", "actor", [])
    oldest = ledger.list_entries(limit=2)
    newest = ledger.list_entries(limit=2, newest_first=True)
    assert [e["invoice_number"] for e in oldest["entries"]] == ["N000", "N001"]
    assert [e["invoice_number"] for e in newest["entries"]] == ["N002", "N001"]
    assert newest["total"] == 3
```

Thêm một ca vào `tests/test_ledger_server.py` theo kiểu các ca `list_entries` hiện có: gọi tool với `newest_first=True` và kiểm `id` giảm dần.

- [ ] **Step 2: Run** `.\.venv\Scripts\python -m pytest tests/test_ledger.py tests/test_ledger_server.py -k newest -v` — Expected: FAIL (unexpected keyword `newest_first`).
- [ ] **Step 3: Implement** tham số trong `Ledger.list_entries` và truyền qua tool; cập nhật docstring tool (một câu: "newest_first=True lists the latest entries first").
- [ ] **Step 4: Run** `.\.venv\Scripts\python -m pytest tests/test_ledger.py tests/test_ledger_server.py -v` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(ledger): list_entries newest_first for the ledger tab`

---

### Task 2: Helpers dùng chung trong `agent/session.py`

**Files:**
- Modify: `agent/session.py`
- Modify: `agent/chat.py` (import `server_dead` thay cho `_server_dead` cục bộ)
- Test: `tests/test_session_helpers.py` (mới); `tests/test_chat.py`, `tests/test_cli_e2e.py` phải vẫn xanh

**Interfaces:**
- Produces:
  - `check_upload_bytes(data: bytes, suffix: str, settings: Settings) -> None` — `UsageError` cùng thông điệp với `check_upload` khi sai đuôi hoặc quá cỡ; `check_upload` gọi lại hàm này sau khi kiểm file tồn tại.
  - `validate_fields(fields: dict) -> dict` — phần kiểm của `parse_edits` (trường ngoài `EDITABLE_FIELDS`, tiền đọc không được), cùng thông điệp; giá trị ép `str(...).strip()`. `parse_edits` dựng dict rồi gọi hàm này.
  - `check_answer(pending: dict, answer: dict) -> dict` — `pending["type"] == "clarify"`: cần `answer["text"]` là chuỗi khác rỗng → `{"text": ...}`; `review`: `answer["action"]` phải trong `pending["allowed"]`; `edit` → `{"action": "edit", "fields": validate_fields(answer.get("fields") or {})}` và `fields` rỗng là lỗi; khác → `{"action": a}`. Sai → `UsageError` tiếng Việt.
  - `server_dead(exc: BaseException) -> bool` — chuyển nguyên `_server_dead` từ `agent/chat.py`.
  - `AgentSession.tools: dict` (giữ lại kết quả `open_tools`); `async AgentSession.read_tool(name: str, args: dict) -> Any` — chỉ cho `"list_entries"`, `"list_categories"`, tên khác `UsageError`; dùng `call_tool`.
  - `AgentSession.start(text: str, file: Path | None = None, user: str = "cli", *, upload: tuple[bytes, str] | None = None)` — `upload=(data, suffix)` kiểm bằng `check_upload_bytes` rồi lưu qua `make_file_store`; truyền cả `file` lẫn `upload` → `UsageError`. Tên trace `"ledger-turn"` khi có file hoặc upload.

- [ ] **Step 1: Write the failing tests** (`tests/test_session_helpers.py`, settings như fixture `s` của `test_chat.py`)

```python
def test_check_upload_bytes_rejects_suffix_and_size(s):
    with pytest.raises(UsageError, match="Chỉ nhận file"):
        check_upload_bytes(b"x", ".exe", s)
    with pytest.raises(UsageError, match="MB"):
        check_upload_bytes(b"0" * (s.max_file_mb * 1024 * 1024 + 1), ".xml", s)
    check_upload_bytes(b"<x/>", ".XML", s)  # suffix case-insensitive, no raise

def test_validate_fields():
    assert validate_fields({"total_amount": " 33.000.000 "}) == {"total_amount": "33.000.000"}
    with pytest.raises(UsageError, match="Không sửa được trường"):
        validate_fields({"tax": "1"})
    with pytest.raises(UsageError, match="không đọc được số tiền"):
        validate_fields({"total_amount": "abc"})

REVIEW = {"type": "review", "allowed": ["approve", "edit", "reject"]}

def test_check_answer():
    assert check_answer({"type": "clarify", "question": "?"}, {"text": " số 12 "}) == {"text": "số 12"}
    assert check_answer(REVIEW, {"action": "approve"}) == {"action": "approve"}
    assert check_answer(REVIEW, {"action": "edit", "fields": {"category": "van_chuyen"}}) == \
        {"action": "edit", "fields": {"category": "van_chuyen"}}
    for bad_pending, bad in [({"type": "clarify"}, {"text": "  "}),
                             ({"type": "review", "allowed": ["approve", "reject"]}, {"action": "edit", "fields": {"category": "x"}}),
                             (REVIEW, {"action": "edit", "fields": {}}),
                             (REVIEW, {"action": "nope"})]:
        with pytest.raises(UsageError):
            check_answer(bad_pending, bad)

async def test_start_with_upload_and_read_tool(s):
    xml = (FIX / "total_mismatch.xml").read_bytes()
    async with AgentSession(s, servers=["invoice", "ledger"], brain=FakeBrain([GHI]), qa=FakeQA()) as session:
        r = await session.start("ghi hóa đơn này", upload=(xml, ".xml"))
        assert r.pending and r.pending["type"] == "review"
        await session.resume(r.thread_id, {"action": "approve"})
        rows = await session.read_tool("list_entries", {"limit": 5, "newest_first": True})
        assert rows["total"] == 1
        with pytest.raises(UsageError):
            await session.read_tool("add_entry", {})
```

(`FIX`, `GHI`, `FakeQA`, fixture `s`: import hoặc chép từ `tests/test_chat.py`.)

- [ ] **Step 2: Run** `.\.venv\Scripts\python -m pytest tests/test_session_helpers.py -v` — Expected: FAIL (ImportError).
- [ ] **Step 3: Implement** các hàm ở Interfaces trong `agent/session.py`; `agent/chat.py` import `server_dead`.
- [ ] **Step 4: Run** `.\.venv\Scripts\python -m pytest tests/test_session_helpers.py tests/test_chat.py tests/test_cli_e2e.py -v` — Expected: PASS.
- [ ] **Step 5: Commit** `refactor(session): shared upload/answer checks, upload bytes, read_tool for the web API`

---

### Task 3: `api.py`

**Files:**
- Create: `api.py`
- Modify: `requirements.txt` (Global Constraints)
- Test: `tests/test_api.py` (mới)

**Interfaces:**
- Consumes: Task 2 (`check_answer`, `server_dead`, `AgentSession.start(upload=)`, `read_tool`, `pending`, `resume`), `QUOTA_MESSAGE`, `is_quota_error`, `ignore_close_errors`, `UsageError`, `TurnResult`; `DEMO_MISSING` từ `agent.chat`.
- Produces:
  - `create_app(settings: Settings, *, servers: list[str] = ["invoice", "ledger", "regulation"], brain=None, qa=None, demo: bool = False) -> FastAPI`
  - `GET /health` → `{"ok": true, "demo": bool}`
  - `POST /turn` multipart `text: str` (Form, bắt buộc), `file: UploadFile | None` → `TurnResult` JSON. Đuôi lấy từ `Path(file.filename).suffix`.
  - `POST /resume` JSON `{"thread_id": str, "answer": dict}` → `TurnResult` JSON. Không có lượt → 404; không còn chờ → 409; `check_answer` lỗi → 400.
  - `GET /entries?limit=50` → `read_tool("list_entries", {"limit": limit, "newest_first": True})`; `limit` ngoài 1..50 → 422 (FastAPI `Query(ge=1, le=50)`).
  - `GET /categories` → `{"categories": [...]}` từ `read_tool("list_categories", {})`.
  - Lỗi: `UsageError` → 400; quota → 503 `QUOTA_MESSAGE`; `server_dead` → 503 `"Server MCP đã dừng, khởi động lại api.py."`; khác → 500 `"Lỗi khi xử lý lượt này (<TênLỗi>)."` và `log_event` chi tiết. Body lỗi luôn `{"detail": "<thông điệp>"}`.
  - `main(argv: list[str] | None = None) -> None`: `--demo`; `uvicorn.run(create_app(...), host="127.0.0.1", port=8000)`.

- [ ] **Step 1: Cài và ghim gói** — thêm các dòng ở Global Constraints vào `requirements.txt`, chạy `.\.venv\Scripts\python -m pip install fastapi==0.168.1 streamlit==1.68.0` rồi `.\.venv\Scripts\python -m pip check`. Expected: "No broken requirements found."

- [ ] **Step 2: Write the failing tests** (`tests/test_api.py`; fixture `client` = `with TestClient(create_app(s, servers=["invoice", "ledger"], brain=brain, qa=qa)) as c`)

```python
def test_health(client): assert client.get("/health").json() == {"ok": True, "demo": False}

def test_question_turn(client):            # FakeBrain([HOI]), FakeQA default
    r = client.post("/turn", data={"text": "tháng này chi bao nhiêu?"}).json()
    assert "33.000.000" in r["reply"] and r["tools_used"] == ["query_summary"] and r["pending"] is None

def test_upload_review_approve_then_entries(client):   # FakeBrain([GHI])
    r = client.post("/turn", data={"text": "ghi hóa đơn này"}, files={"file": ("hd.xml", XML)}).json()
    assert r["pending"]["type"] == "review"
    done = client.post("/resume", json={"thread_id": r["thread_id"], "answer": {"action": "approve"}}).json()
    assert done["outcome"] == "written"
    again = client.post("/resume", json={"thread_id": r["thread_id"], "answer": {"action": "approve"}})
    assert again.status_code == 409
    assert client.get("/entries").json()["total"] == 1

def test_bad_money_edit_keeps_turn_pending(client):    # FakeBrain([GHI])
    r = client.post("/turn", data={"text": "ghi"}, files={"file": ("hd.xml", XML)}).json()
    bad = client.post("/resume", json={"thread_id": r["thread_id"],
                                       "answer": {"action": "edit", "fields": {"total_amount": "abc"}}})
    assert bad.status_code == 400 and "số tiền" in bad.json()["detail"]
    ok = client.post("/resume", json={"thread_id": r["thread_id"], "answer": {"action": "reject"}})
    assert ok.status_code == 200

def test_bad_upload(client):
    assert client.post("/turn", data={"text": "ghi"}, files={"file": ("x.exe", b"MZ")}).status_code == 400

def test_unknown_thread(client):
    assert client.post("/resume", json={"thread_id": "nope", "answer": {"action": "approve"}}).status_code == 404

def test_failed_turn_does_not_break_next(client):      # FakeQA(RuntimeError("boom"), QAResult(...)), FakeBrain([HOI, HOI])
    first = client.post("/turn", data={"text": "a?"})
    assert first.status_code == 500 and "RuntimeError" in first.json()["detail"]
    assert client.post("/turn", data={"text": "b?"}).status_code == 200

def test_quota_is_503(client):                          # FakeQA(exc with status_code=429)
    r = client.post("/turn", data={"text": "a?"})
    assert r.status_code == 503 and r.json()["detail"] == QUOTA_MESSAGE

def test_categories(client): assert "van_chuyen" in client.get("/categories").json()["categories"]
```

`XML = (FIX / "total_mismatch.xml").read_bytes()` ở đầu module. Quota: `FakeQA` raise một exception có thuộc tính `status_code = 429`. Fixture nhận brain/qa theo test (ví dụ `@pytest.fixture` factory `make_client(brain, qa)`); `FIX`, `GHI`, `HOI`, `FakeQA` như `tests/test_chat.py`. Nếu `"van_chuyen"` không có trong danh mục mặc định thì dùng một danh mục có thật từ `db/schema.sql`.

- [ ] **Step 3: Run** `.\.venv\Scripts\python -m pytest tests/test_api.py -v` — Expected: FAIL (`ModuleNotFoundError: api`).
- [ ] **Step 4: Implement** `api.py` theo Interfaces. Session mở trong `lifespan` bằng `AsyncExitStack`, lưu ở `app.state.session`; một `asyncio.Lock` ở `app.state.lock` bọc mọi lời gọi session (spec 5.3). Bắt lỗi bằng `try/except` trong mỗi endpoint hoặc một helper chung, không dùng middleware. `ignore_close_errors()` gọi đầu lifespan. Docstring đầu file ghi hai lệnh chạy (spec 5.1).
- [ ] **Step 5: Run** `.\.venv\Scripts\python -m pytest tests/test_api.py -v` — Expected: PASS.
- [ ] **Step 6: Kiểm tay** `.\.venv\Scripts\python api.py --demo`, rồi `curl http://127.0.0.1:8000/health` và `curl "http://127.0.0.1:8000/entries?limit=3"`. Expected: `{"ok":true,"demo":true}` và JSON bút toán demo. Dừng tiến trình.
- [ ] **Step 7: Commit** `feat(api): FastAPI backend over AgentSession (turn, resume, entries, categories)`

---

### Task 4: `demo_ui.py`

**Files:**
- Create: `demo_ui.py`
- Test: `tests/test_demo_ui.py` (mới, chỉ hàm thuần)

**Interfaces:**
- Consumes: endpoint của Task 3.
- Produces (hàm thuần, import được mà không chạy trang; trang chạy trong `main()` dưới `if __name__ == "__main__":` — `streamlit run` đặt `__name__ == "__main__"`):
  - `fmt_vnd(value: int | None) -> str` — `24386400` → `"24.386.400"`, `None` → `""`.
  - `changed_fields(proposal: dict, form: dict[str, str], category_before: str | None, category_after: str) -> dict[str, str]` — so sánh sau khi `strip()`; trường tiền so sánh theo chuỗi đã `fmt_vnd` của giá trị gốc; đổi danh mục → `"category"`.
  - `meta_line(r: dict) -> str` — `"list_entries · add_entry · 2,3 s"`, thêm `" · [trace](url)"` khi có `trace_url`; không có tool thì chỉ thời gian.
  - `DEFAULT_FILE_TEXT = "ghi hóa đơn này"`.

- [ ] **Step 1: Write the failing tests**

```python
from demo_ui import changed_fields, fmt_vnd, meta_line

def test_fmt_vnd(): assert fmt_vnd(24386400) == "24.386.400" and fmt_vnd(None) == ""

def test_changed_fields_only_real_changes():
    proposal = {"seller_name": "Cty A", "total_amount": 24386400, "invoice_date": "2026-12-01"}
    form = {"seller_name": " Cty A ", "total_amount": "24.386.400", "invoice_date": "2026-12-02"}
    assert changed_fields(proposal, form, "dien_nuoc", "dien_nuoc") == {"invoice_date": "2026-12-02"}
    assert changed_fields(proposal, {**form, "invoice_date": "2026-12-01"}, "dien_nuoc", "van_chuyen") == \
        {"category": "van_chuyen"}

def test_meta_line():
    assert meta_line({"tools_used": ["list_entries"], "ms": 2300, "trace_url": None}) == "list_entries · 2,3 s"
    assert meta_line({"tools_used": [], "ms": 1000, "trace_url": "http://t"}) == "1,0 s · [trace](http://t)"
```

- [ ] **Step 2: Run** `.\.venv\Scripts\python -m pytest tests/test_demo_ui.py -v` — Expected: FAIL (ImportError).
- [ ] **Step 3: Implement** `demo_ui.py`: các hàm thuần ở trên, và `main()` vẽ trang theo spec 5.4:
  - `st.set_page_config(page_title="Trợ lý kế toán")`; gọi `/health` một lần mỗi lần chạy script, lỗi kết nối → `st.error("Chưa kết nối được api.py ở <API_URL>; chạy .\\.venv\\Scripts\\python api.py")` rồi `st.stop()`; `demo` → nhãn "sổ demo".
  - `st.tabs(["Chat", "Sổ"])`.
  - Chat: `session_state` giữ `history` (list `(role, text, meta)`), `pending`, `thread_id`. Không chờ: `st.file_uploader` (type `xml, pdf, jpg, jpeg, png`) + `st.chat_input`; file mà không chữ → `DEFAULT_FILE_TEXT`; tin người dùng ghi kèm tên file. Chờ `clarify`: câu hỏi là tin trợ lý, `st.chat_input` gửi `/resume {"text"}`. Chờ `review` có `"edit"`: `st.form` với `st.text_input` mỗi trường của `proposal` (tiền qua `fmt_vnd`), `st.selectbox` danh mục từ `/categories` (mặc định `pending["category"]["name"]` nếu có), nút theo `allowed` (`approve` "Duyệt", `edit` "Lưu bản sửa", `reject` "Từ chối"); "Lưu bản sửa" gửi `changed_fields(...)`, rỗng → `st.warning("Chưa sửa trường nào.")`. Chờ `review` có `patch`: hiện trước/sau, Duyệt/Từ chối. Nút "Bỏ lượt" xóa `pending` ở trang. Lỗi HTTP → `st.error(resp.json()["detail"])`, giữ nguyên `pending`. Sau mỗi phản hồi `st.rerun()`.
  - Sổ: nút "Làm mới"; `GET /entries?limit=50`; `st.dataframe` với cột tiền định dạng `fmt_vnd`; dòng `f"Tổng {total} bút toán, hiện {len(entries)} mới nhất."`. Lượt có `outcome` `written` hoặc `updated` → xóa cache để tab Sổ đọc lại (không dùng `st.cache_data` thì không cần gì).
- [ ] **Step 4: Run** `.\.venv\Scripts\python -m pytest tests/test_demo_ui.py -v` — Expected: PASS.
- [ ] **Step 5: Kiểm tay** — chạy `.\.venv\Scripts\python api.py` và `.\.venv\Scripts\streamlit run demo_ui.py`, đi các luồng: hỏi một câu (thấy dòng tool/thời gian); tải `tests/fixtures/einvoice/total_mismatch.xml` → thẻ duyệt → sửa một trường → Lưu bản sửa → Duyệt; tab Sổ thấy bút toán mới ở dòng đầu; tải lại cùng file → báo trùng; tắt `api.py` → trang báo chưa kết nối. Ghi lại luồng nào không chạy.
- [ ] **Step 6: Commit** `feat(ui): Streamlit page with Chat and Ledger tabs`

---

### Task 5: Tài liệu

**Files:**
- Modify: `README.md`, `README.vi.md`
- Modify: `Proposal Trợ lý kế toán SMB bằng giọng nói + ảnh hóa đơn.md` và bản `.docx` cùng tên

- [ ] **Step 1: README (en + vi)** — mục chạy giao diện với hai lệnh (spec 5.1), cạnh mục `agent.chat` (~dòng 119); bảng "Status by phase": dòng 2b ghi giọng nói dời lại, dòng 5 "giao diện web (5a) xong; README cài đặt, sơ đồ, video chưa làm".
- [ ] **Step 2: Proposal md** — mục 9 bảng phase: hàng 2b thêm "giọng nói dời lại 15/12/2026"; hàng 5 thêm "`api.py`, `demo_ui.py` đã làm 15/12/2026 (5a)". A.7: thay code cho khớp bản đã làm (bỏ `/threads`, `TENANT`, `check_owner`, `st.audio_input`; thêm `/entries`, `/categories`, tab Sổ, `asyncio.Lock`) — mô tả và rút gọn code, không chép toàn bộ file. Mục 6 bảng "Công nghệ đã chốt": thêm `fastapi`, `streamlit`. Phụ lục B: một dòng 15/12/2026 ghi quyết định (dời speech; làm giao diện trước đánh giá; API trên `AgentSession`, khóa tuần tự, `newest_first`; thêm gói) và lý do (người dùng muốn dùng và hình dung agent trước khi đo).
- [ ] **Step 3: Proposal docx** — áp cùng các thay đổi bằng python-docx giữ style (`Code`, `CodeChar`, `Heading2/3`, nhân bản dòng bảng); rồi so chữ docx với md ở các đoạn đã sửa, và quét từ khóa cũ (`/threads`, `check_owner`, `audio_input`) ở cả hai bản.
- [ ] **Step 4: Run** `.\.venv\Scripts\python -m pytest -q` — Expected: toàn bộ PASS (test cần GPU/model bị skip như trước).
- [ ] **Step 5: Commit** `docs: Phase 5a web UI in README and proposal; speech deferred`
