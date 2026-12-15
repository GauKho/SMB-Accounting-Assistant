# Tách smoke test khỏi luồng chính — Design (ngắn)

> Status: duyệt 16/12/2026.

**Mục đích.** Code, dữ liệu và trace của smoke test không lẫn vào luồng chính (`api.py`, `agent.chat`, `agent.cli`), để không gọi nhầm và không đọc nhầm trace.

**Hiện trạng.**
- `agent/mcp_client.py` (module chính) chứa `run_smoke` và `_build_smoke_client`, khởi chạy `scripts.smoke_mcp_server`.
- `scripts/smoke_qa.py` dùng chung `data/checkpoints_demo.db` với `api.py --demo` và `agent.chat --demo`.
- Trace smoke và trace thật cùng nằm ở môi trường Langfuse `default`: 54/86 trace từ 13/12 là `smoke_qa`.

**Làm.**
1. Chuyển `run_smoke` và `_build_smoke_client` vào script smoke client; `agent/mcp_client.py` không còn chữ "smoke".
2. Gom `smoke_mcp_server`, `smoke_mcp_client`, `smoke_qa`, `smoke_supabase` vào package `scripts/smoke/` (chạy `python -m scripts.smoke.<tên>`). `check_llm`, `check_rag` giữ chỗ cũ vì là bước cài đặt trong README.
3. `smoke_qa` dùng `data/checkpoints_smoke.db`.
4. `scripts/smoke/__init__.py` đặt `LANGFUSE_TRACING_ENVIRONMENT=smoke` (setdefault: biến shell vẫn thắng), trước khi bất kỳ client Langfuse nào được tạo; luồng chính giữ `default`.
5. Sửa test, README (en, vi), Phụ lục B của proposal (md + docx); chạy toàn bộ test.

**Không làm.** Không đổi hành vi agent; không chuyển trace smoke cũ (Langfuse không đổi được môi trường của trace đã gửi); không đổi `check_llm`, `check_rag`.

**Cách đã cân nhắc.** Chỉ dùng tag `smoke_qa` (hiện trạng): lọc được nhưng mặc định vẫn lẫn. Tách project Langfuse riêng: sạch nhất nhưng cần cặp khóa thứ hai. Chọn biến môi trường: Langfuse khuyên dùng, không cần khóa mới, bộ lọc Environment áp cho mọi màn hình.
