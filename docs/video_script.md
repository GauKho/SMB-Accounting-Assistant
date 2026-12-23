# Kịch bản video demo (2:30–3:00)

Mục tiêu: người xem (nhà tuyển dụng) hiểu bài toán trong 15 giây, thấy agent làm 4 việc thật trên trang web, rồi thấy con số đánh giá. Quay màn hình kèm giọng nói; nếu nộp cho công ty nước ngoài thì giữ lời tiếng Việt và thêm phụ đề tiếng Anh (cột cuối).

## Chuẩn bị (làm trước khi quay)

1. Kiểm hạn mức LLM: hỏi thử một câu trong `agent.chat`; nếu gặp 429 thì chờ, đừng quay lúc sắp hết lượt.
2. Làm mới sổ demo và tạo bộ hóa đơn riêng cho video. Sổ demo đã chứa các hóa đơn sạch của `data/synth_invoices`, nên tải chúng lên sẽ bị báo trùng; bộ `data/video_invoices` (seed 7) chưa có trong sổ:
   ```powershell
   Remove-Item data\ledger_demo.db -ErrorAction SilentlyContinue
   .\.venv\Scripts\python -m scripts.seed_ledger
   .\.venv\Scripts\python -m scripts.gen_invoices --n 12 --seed 7 --out data/video_invoices
   ```
   Trong bộ này: `INV-0008` sạch, văn phòng phẩm 2.264.200 ₫; `INV-0002` sai tổng tiền; `INV-0004` sạch, sửa chữa 18.353.500 ₫ (vượt hạn mức 5 triệu).
3. Bật Langfuse nếu muốn quay cảnh trace (tùy chọn).
4. Chạy backend và trang (hai terminal):
   ```powershell
   .\.venv\Scripts\python api.py --demo
   .\.venv\Scripts\streamlit run demo_ui.py
   ```
   Chờ `Uvicorn running`, mở http://127.0.0.1:8501, phóng to trình duyệt 125%.
5. Tắt thông báo hệ điều hành, đóng tab có `.env`, email hay thông tin cá nhân. Chỉ dùng hóa đơn giả (mã số thuế bắt đầu bằng `99`).
6. Tập một lượt đủ kịch bản trước khi quay: câu trả lời của LLM thay đổi giữa các lần, nên chọn lượt quay có câu trả lời gọn.

Công cụ: OBS Studio hoặc Xbox Game Bar (Win + G), 1920×1080, 30 fps. Cắt bỏ đoạn chờ LLM (5–30 giây) khi dựng, và ghi chú "đã cắt thời gian chờ" ở cuối video cho trung thực.

## Các cảnh

| # | Thời gian | Màn hình | Thao tác | Lời nói | Phụ đề tiếng Anh |
|---|---|---|---|---|---|
| 1 | 0:00–0:15 | Trang chat, tiêu đề `· sổ demo` | Không thao tác | "Chủ cửa hàng nhỏ nhận hóa đơn GTGT dạng XML, PDF hay ảnh chụp, và phải ghi sổ đúng luật. Đây là trợ lý giúp họ ghi sổ và hỏi sổ, hỏi luật bằng tiếng Việt." | A Vietnamese assistant that records VAT invoices and answers ledger and tax-law questions. |
| 2 | 0:15–0:40 | Tab Chat | Upload `data/video_invoices/xml/INV-0008.xml` → **Gửi INV-0008.xml** | "Hóa đơn hợp lệ, dưới hạn mức 5 triệu: agent đọc, kiểm 9 luật kế toán, chọn danh mục và ghi sổ luôn." | A clean invoice under the limit is checked and posted automatically. |
| 3 | 0:40–1:10 | Tab Chat, khung vàng | Upload `data/video_invoices/xml/INV-0002.xml` → Gửi; chỉ vào lý do `TOTAL_MATCH`; bấm **Từ chối** | "Hóa đơn này có tổng tiền không khớp. Agent không tự ghi mà dừng lại, nói rõ lý do và chờ người duyệt. Tôi từ chối." | Rule violations stop for human review, with the reason shown. |
| 4 | 1:10–1:25 | Tab Chat | Upload `data/video_invoices/xml/INV-0004.xml` → Gửi; sửa nhanh danh mục nếu cần; bấm **Duyệt** | "Hóa đơn đúng nhưng vượt hạn mức cũng phải qua người duyệt. Tôi duyệt, bút toán được ghi." | Invoices above the amount limit also need approval. |
| 5 | 1:25–1:45 | Tab Chat | Gõ `Chi quý này so với quý trước tăng bao nhiêu phần trăm?` | "Câu hỏi tự do về sổ: agent viết SQL, chạy trên kết nối chỉ đọc, và số liệu lấy từ sổ chứ không do LLM tự nghĩ." | Free-form questions become read-only SQL; numbers come from the ledger. |
| 6 | 1:45–2:15 | Tab Chat | Gõ `Chứng từ điện tử được lập ở đâu, và chứng từ lập không đúng quy định thì có được dùng để hạch toán không?`; chỉ vào dòng **Căn cứ** | "Câu hỏi về luật: agent tìm trong 15 văn bản, kèm cả Điều mà đoạn luật dẫn chiếu tới. Dòng Căn cứ do code viết từ đúng các đoạn đã tìm, nên không có trích dẫn bịa." | Legal answers cite only passages actually retrieved, including referenced articles. |
| 7 | 2:15–2:25 | Tab Chat | Gõ `Thủ tục đăng ký hộ kinh doanh cá thể gồm những bước nào?` | "Câu ngoài phạm vi thì agent nói không tìm thấy quy định phù hợp, thay vì đoán." | Out-of-scope questions are refused instead of guessed. |
| 8 | 2:25–2:35 | Tab **Sổ** | **Làm mới**; chỉ vào hai bút toán vừa ghi | "Sổ có đúng hai bút toán vừa duyệt; hóa đơn bị từ chối không có trong sổ." | Only approved invoices reach the ledger. |
| 9 | 2:35–3:00 | README trên GitHub, bảng Kết quả | Cuộn chậm | "Mọi thay đổi đều được đo: đọc hóa đơn 200/200, ghi sổ 100 hóa đơn không ghi sai lần nào khi chưa duyệt, trả lời luật đúng 96% trên bộ câu kiểm riêng. Code, eval và nhật ký thiết kế ở link GitHub." | Every change is measured; code, evals and design log are on GitHub. |

Cảnh tùy chọn (nếu máy có GPU và còn thời gian): mở `data/video_invoices/pdf/INV-0003.pdf` trên màn hình, chụp bằng điện thoại, rồi upload ảnh `.jpg` đó để thấy ảnh được đọc bằng model chạy trên máy (lần đầu mất khoảng 15 giây nạp model) và luôn qua người duyệt. Cảnh trace: bấm link Langfuse dưới một câu trả lời để thấy các bước agent gọi tool.

## Nếu có sự cố khi quay

| Gặp | Làm |
|---|---|
| `LLM đã hết lượt gọi (429)` | Dừng quay, chờ hoặc đổi model trong `.env`, chạy lại `api.py` |
| Câu trả lời dài, lan man hoặc có cảnh báo ⚠ | Gửi lại câu đó ở lượt sau, giữ lượt gọn khi dựng |
| Hóa đơn báo trùng | Đã ghi ở lần tập: xóa `data/ledger_demo.db`, chạy lại `scripts.seed_ledger`, rồi chạy lại `api.py --demo` |
| Câu ở cảnh 5 trả về 0 | Sổ demo không có số liệu quý trước theo ngày hôm nay: đổi thành `Tháng này chi bao nhiêu theo danh mục?` |

## Ảnh chụp cho README

Chụp trong lúc tập, lưu vào `docs/images/` rồi gắn vào phần "Tóm tắt dự án" / "At a glance":

- `review_card.png`: khung vàng của cảnh 3 (lý do `TOTAL_MATCH`, các nút Duyệt / Từ chối).
- `legal_answer.png`: câu trả lời cảnh 6 có dòng Căn cứ.
- `ledger_tab.png`: tab Sổ ở cảnh 8.

Gắn bằng dòng Markdown, ví dụ `![Thẻ duyệt hóa đơn](docs/images/review_card.png)`.

## Sau khi quay

1. Đưa lên YouTube ở chế độ **Không công khai** (unlisted), tiêu đề ví dụ "SMB Accounting Assistant: LangGraph + MCP + RAG demo".
2. Thay dòng "Video demo" ở đầu `README.md` và `README.vi.md` bằng link.
3. Trong email ứng tuyển: một câu mô tả, link GitHub, link video, và (khi có) link demo chạy thật kèm mã truy cập.
