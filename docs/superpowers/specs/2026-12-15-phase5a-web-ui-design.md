# Phase 5a — Giao diện web (FastAPI + Streamlit) Design Spec

> Status: chờ duyệt (2026-12-15). Phần đầu của phase 5 trong proposal (mục 9, A.7). Phần speech của 2b dời lại; phase 4 (đánh giá) làm sau phần này.

## 1. Mục đích

Người dùng muốn một giao diện trên trình duyệt để **tự dùng agent và dễ hình dung nó làm gì**, thay cho `agent.cli` và khung chat terminal `agent.chat`. Không phải sản phẩm cho người khác, không cần đăng nhập.

Thành công khi: chạy hai lệnh, mở trình duyệt, gõ câu hỏi hoặc tải hóa đơn lên, duyệt/sửa/từ chối bằng nút bấm, thấy agent đã gọi tool gì, và mở tab Sổ thấy bút toán vừa ghi.

## 2. Mục tiêu / không làm

**Làm**
- `api.py`: FastAPI giữ một `AgentSession` mở suốt đời tiến trình; endpoint cho lượt mới, trả lời lượt đang chờ, xem sổ.
- `demo_ui.py`: Streamlit, hai tab: **Chat** và **Sổ**.
- Tab Chat: khung chat; tải một file hóa đơn (xml/pdf/jpg/jpeg/png) kèm câu lệnh; thẻ duyệt khi graph dừng ở `human_review`; câu hỏi lại khi dừng ở `clarify`; dưới mỗi câu trả lời hiện tool đã gọi, thời gian, link trace Langfuse (nếu bật).
- Tab Sổ: bảng bút toán gần nhất, nút làm mới.
- `--demo` dùng sổ demo như `agent.chat`.

**Không làm (non-goals)**
- Ghi âm, `st.audio_input`, `speech-mcp` (dời lại).
- Đăng nhập, nhiều người dùng, `TENANT`, `check_owner`, triển khai ra ngoài localhost.
- Sửa hoặc xóa bút toán từ tab Sổ; lọc/tìm kiếm trong tab Sổ; biểu đồ.
- Phần còn lại của phase 5: README cài đặt trên Windows, sơ đồ kiến trúc, video.
- Lưu lịch sử chat qua lần tải lại trang.

**Anti-goals**
- Đưa logic nghiệp vụ vào Streamlit, hoặc gọi graph từ Streamlit (lỗi event loop, A.7).
- Mở API ra mạng ngoài: không có xác thực, nên chỉ bind `127.0.0.1`.

## 3. Ràng buộc

- Python 3.11, venv sẵn có, Windows. Thêm `fastapi` và `streamlit` vào `requirements.txt`, ghim phiên bản như các gói khác; `uvicorn`, `python-multipart`, `requests` đã có.
- `AgentSession` (`agent/session.py`) là lối vào duy nhất tới graph, dùng chung với `agent.cli`, `agent.chat`. Không nhân bản logic của nó.
- Server MCP chạy stdio, một phiên giữ mở; graph và tool không được gọi đồng thời từ nhiều lượt (xem 5.3).
- Kiểm file upload giống `check_upload`: đuôi trong `ALLOWED_SUFFIXES`, không quá `max_file_mb`.

## 4. Các cách đã cân nhắc

| Cách | Đánh đổi | Kết luận |
|---|---|---|
| **A. FastAPI + Streamlit (A.7)** | Hai lệnh chạy, thêm hai gói; Streamlit có sẵn chat, form, bảng nên ít code; endpoint dùng lại được cho điện thoại và eval | **Chọn** (người dùng chọn 15/12/2026) |
| B. Chỉ Streamlit gọi `AgentSession` | Một tiến trình nhưng Streamlit chạy lại script mỗi thao tác, phiên MCP/checkpoint gắn vào loop đã đóng; phải tự chạy loop ở thread riêng | Bỏ |
| C. FastAPI phục vụ trang HTML/JS tự viết | Một lệnh, không Streamlit, nhưng tự viết chat, form duyệt, bảng bằng JS | Bỏ: nhiều code hơn mà không thêm gì cho nhu cầu |

Tab Sổ do người dùng yêu cầu thêm.

## 5. Thiết kế

### 5.1 Chạy

```
.\.venv\Scripts\python api.py [--demo]          # http://127.0.0.1:8000, nạp MCP server + model quy định
.\.venv\Scripts\streamlit run demo_ui.py        # mở trình duyệt; API_URL mặc định http://127.0.0.1:8000
```

`--demo`: `database_path=data/ledger_demo.db`, `checkpoint_path=data/checkpoints_demo.db`, như `agent.chat`; sổ demo chưa có thì báo cách tạo (thông điệp `DEMO_MISSING` của chat) và thoát.

Server MCP: `["invoice", "ledger", "regulation"]`, như `agent.chat`.

### 5.2 Endpoint (`api.py`)

| Endpoint | Vào | Ra |
|---|---|---|
| `GET /health` | — | `{"ok": true, "demo": bool}` |
| `POST /turn` | multipart: `text` (bắt buộc), `file` (tùy chọn) | `TurnView` |
| `POST /resume` | JSON `{"thread_id": str, "answer": dict}` | `TurnView` |
| `GET /entries?limit=50` | `limit` 1..50 | `{"entries": [...], "total": int}` từ tool `list_entries(limit, newest_first=True)` |
| `GET /categories` | — | kết quả tool `list_categories`, dùng cho ô chọn danh mục ở thẻ duyệt |

`TurnView` = các trường của `TurnResult` (`thread_id`, `reply`, `pending`, `outcome`, `tools_used`, `ms`, `trace_url`).

- Không có `POST /threads` như A.7: `AgentSession.start` tự tạo `thread_id` mỗi lượt mới; client chỉ giữ `thread_id` của lượt đang chờ.
- `/resume` kiểm trước bằng `session.pending(thread_id)`: không còn chờ → 409; `answer` không hợp lệ với bước đang chờ (action ngoài `allowed`, trường sửa sai, số tiền không đọc được) → 400 với thông điệp tiếng Việt. Dùng lại `parse_edits` cho `fields` (nó nhận list `KEY=VALUE`; API nhận dict nên chuyển, hoặc tách phần kiểm dict ra để cả hai dùng — builder chọn cách ít thay đổi hơn).
- Upload: đọc bytes, kiểm đuôi và kích thước như `check_upload`, lỗi → 400. `AgentSession.start` hiện nhận `Path`; thêm khả năng nhận bytes + đuôi (ví dụ tham số `data: bytes, suffix: str`) để không phải ghi file tạm. `agent.cli`, `agent.chat` vẫn chạy như cũ.
- `/entries`, `/categories`: gọi tool qua phiên MCP đang mở; `AgentSession` cần giữ `tools` (hiện là biến cục bộ trong `__aenter__`) và có một hàm gọi tool đọc.
- Lỗi khi chạy lượt: 429 từ LLM → 503 với `QUOTA_MESSAGE`; server MCP chết → 503 "khởi động lại api.py"; lỗi khác → 500 với thông điệp chung, chi tiết vào log. Một lượt lỗi không làm hỏng các lượt sau (giống `chat_loop`).
- `ignore_close_errors()` gọi trong lifespan, như `run_chat`.
- Dựng app bằng một hàm nhận `settings`, `servers`, `brain`, `qa` (mặc định như 5.1) để test thay brain/qa giả và bỏ `regulation` (khỏi nạp model); `python api.py` gọi hàm này rồi `uvicorn.run(..., host="127.0.0.1", port=8000)`.

### 5.3 Đồng thời

Một `asyncio.Lock` bọc mọi lời gọi tới session (`start`, `resume`, `pending`, gọi tool đọc). Một người dùng nên chờ khóa là đủ. *(quyết định của người viết spec)*

### 5.4 Trang (`demo_ui.py`)

Streamlit chỉ gọi HTTP (`requests`), không import `agent.*`.

```
┌ Trợ lý kế toán ─────────────────────── [sổ demo] ┐
│  [ Chat ]  [ Sổ ]                                 │
│                                                   │
│  👤 ghi hóa đơn này  (INV-0001.xml)               │
│  🤖 Đã ghi bút toán #12 ...                       │
│     list_entries · add_entry · 2,3 s · trace ↗    │
│                                                   │
│  ┌ Cần duyệt: over_limit, source:image ────────┐  │
│  │ seller_name   [Công ty ...            ]     │  │
│  │ total_amount  [24.386.400             ]     │  │
│  │ danh mục      [sua_chua_bao_tri ▾]          │  │
│  │ [Duyệt] [Lưu bản sửa] [Từ chối] [Bỏ lượt]   │  │
│  └─────────────────────────────────────────────┘  │
│  📎 [Chọn file hóa đơn]   [ Gõ lệnh...      ] ⏎   │
└───────────────────────────────────────────────────┘
```

**Tab Chat**
- Lịch sử chat trong `st.session_state` (mất khi tải lại trang).
- Không có lượt chờ: ô tải file + ô nhập lệnh (`st.chat_input` hoặc form). Có file mà không có chữ → dùng câu mặc định "ghi hóa đơn này". Gửi → `POST /turn`.
- `pending.type == "clarify"`: hiện câu hỏi như tin nhắn của trợ lý; câu người dùng gõ tiếp theo → `POST /resume` với `{"text": ...}`.
- `pending.type == "review"`, chứng từ mới (`"edit" in allowed`): form, mỗi trường của `proposal` là một ô nhập (tiền hiển thị dạng `24.386.400`), ô chọn danh mục lấy từ `/categories`, mặc định là `pending.category`. Nút theo `allowed`: Duyệt / Lưu bản sửa / Từ chối. "Lưu bản sửa" chỉ gửi trường đã đổi.
- `pending.type == "review"`, sửa bút toán (có `patch`): hiện trước/sau, nút Duyệt / Từ chối.
- Nút **Bỏ lượt** khi đang chờ: chỉ bỏ ở phía trang (như `/huy` của chat), không gọi API.
- Khi đang chờ duyệt thì ẩn ô nhập lệnh (A.7).
- Dưới mỗi câu trả lời: `tools_used`, thời gian (giây), link trace nếu có.
- Lỗi HTTP: `st.error` với thông điệp từ API; không thấy API → "Chưa kết nối được api.py ở <API_URL>; chạy python api.py".

**Tab Sổ**
- `GET /entries?limit=50`, hiển thị `st.dataframe`: các cột có trong kết quả `list_entries` (id, ngày, người bán, ký hiệu/số, tổng tiền, danh mục, ...), tiền định dạng VNĐ. Dòng "tổng N bút toán". Nút "Làm mới". 
- Thứ tự dòng: mới nhất trước. `list_entries` hiện `ORDER BY e.id` tăng dần rồi `LIMIT`, nên sổ trên 50 dòng sẽ chỉ trả 50 dòng cũ nhất. Thêm tham số `newest_first: bool = False` cho `Ledger.list_entries` và tool `list_entries` (`ORDER BY e.id DESC` khi bật); mặc định giữ nguyên để `find_entry`, `check_duplicate`, `qa_agent` không đổi hành vi. Thêm test cho tham số này ở `test_ledger.py`. *(quyết định của người viết spec)*
- Tải lại sau lượt có `outcome` là `written` hoặc `updated`.

### 5.5 Kiểm thử

- `tests/test_ledger.py`: `newest_first`.
- `tests/test_api.py`: `fastapi.testclient.TestClient` với `AgentSession` chạy brain giả (`tests/fake_brain.py`) và `qa` giả như `test_chat.py`/`test_cli_e2e.py`: lượt hỏi đáp; ghi hóa đơn XML tự ghi; hóa đơn phải duyệt → `pending` → `/resume` approve và edit; `/resume` thread không chờ → 409; action không cho phép → 400; file sai đuôi/quá cỡ → 400; `/entries` thấy bút toán vừa ghi.
- `demo_ui.py`: kiểm tay bằng cách chạy hai lệnh và đi hết các luồng ở mục 1; tùy chọn một test `streamlit.testing.v1.AppTest` với API giả nếu rẻ.

### 5.6 Tài liệu

- README (en, vi): mục chạy giao diện (hai lệnh ở 5.1), dòng phase 5 trong bảng trạng thái.
- Proposal md + docx: mục 9 (phase 2b: speech dời lại; phase 5: giao diện đã làm phần 5a), A.7 (bỏ `/threads`, `TENANT`, ô ghi âm; thêm `/entries`, `/categories`, tab Sổ), mục 6 (bảng công nghệ: `fastapi`, `streamlit`), Phụ lục B (một dòng 15/12/2026).

## 6. Để lại cho người code

- Phiên bản ghim của `fastapi` và `streamlit` (chọn bản hợp với `pydantic==2.14.4` và Python 3.11, `pip check` sạch).
- Cách tách kiểm `fields` dùng chung giữa `parse_edits` và `/resume`.
- Bố cục chi tiết, chữ trên nút, định dạng cột của tab Sổ, trong khuôn ở 5.4.
- Có viết `AppTest` hay không.
