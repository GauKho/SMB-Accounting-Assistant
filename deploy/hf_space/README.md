---
title: SMB Accounting Assistant
emoji: 🧾
colorFrom: blue
colorTo: green
sdk: gradio
sdk_version: 6.34.0
python_version: "3.12"
app_file: demo_gradio.py
pinned: false
short_description: Vietnamese invoice and tax-law assistant (LangGraph, MCP, RAG)
---

# Trợ lý kế toán cho cửa hàng nhỏ · bản demo

Ghi hóa đơn GTGT vào sổ, hỏi số liệu trong sổ và tra quy định hóa đơn, thuế bằng tiếng Việt. Agent LangGraph gọi ba MCP server (đọc hóa đơn, sổ SQLite, tra quy định bằng BM25 + bge-m3 + reranker); hóa đơn sai luật hoặc vượt hạn mức phải qua người duyệt.

Code, đánh giá và nhật ký thiết kế: https://github.com/GauKho/SMB-Accounting-Assistant

**Mã truy cập** có trong thư ứng tuyển.

Bản demo này khác bản chạy trên máy:

- Tìm quy định chạy trên CPU: một câu hỏi mất 10–60 giây. Lần mở đầu sau khi Space ngủ mất 3–5 phút (tải model tìm kiếm).
- Chỉ nhận hóa đơn XML và PDF có lớp chữ. Đọc ảnh đã tắt.
- Mọi người dùng chung một sổ demo, xóa sạch mỗi lần Space khởi động lại. Hóa đơn mẫu tải ở mục "Hóa đơn mẫu"; báo trùng nghĩa là người khác đã ghi hóa đơn đó.
- Chỉ dùng dữ liệu giả. Câu hỏi và nội dung hóa đơn được gửi tới một LLM bên ngoài.
- Giới hạn số lượt hỏi mỗi ngày để giữ hạn mức LLM.
