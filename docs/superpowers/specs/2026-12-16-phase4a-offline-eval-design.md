# Phase 4a: đánh giá không gọi LLM (trích xuất, luật, gate, truy hồi quy định)

Ngày: 16/12/2026. Thuộc phase 4 ở mục 9 của proposal; phần gọi LLM (E3 nhánh SQL, chạy đầu-cuối) để phase 4b.

## Mục tiêu

Có bảng số đầu tiên cho mục 7, chạy lại được bằng một lệnh, không tốn lượt gọi LLM:

1. **Trích xuất và luật A.4** trên 200 hóa đơn giả `data/synth_invoices` (XML, PDF có lớp chữ; ảnh khi có `--images`).
2. **E2 rút gọn**: tỉ lệ ghi sai mà không hỏi (silent error) và tỉ lệ phải duyệt của `G0_no_hitl`, `G2_rules` và gate mặc định.
3. **E1 rút gọn**: `R1_bm25`, `R2_dense`, `R3_hybrid`, `R3r_hybrid_rerank` trên tập hỏi quy định mở rộng; kiểm lại ngưỡng `RAG_MIN_SCORE` = 0,7.

## Quyết định

- **Một lệnh**: `python -m eval.run_eval invoices|rag`, in bảng Markdown, ghi JSON vào `eval/results/` (thư mục bị gitignore, trừ file kết quả được chọn đưa vào README).
- **Ngày tham chiếu** của luật `DATE_RANGE` là `generated_on` của từng nhãn, không phải hôm nay; `Settings(_env_file=None, shop_tax_id=SHOP_TAX_ID)` giống lúc sinh nhãn.
- **Gate không gọi LLM**: tách phần quyết định của `Nodes.gate` thành hàm thuần `gate_decision(invoice, checks, category_conf, settings)`; eval truyền `category_conf=1.0` nên bỏ qua `low_conf:category` (ghi rõ trong báo cáo). Ba chế độ:
  - `G0_no_hitl`: luôn `auto`.
  - `G2_rules`: `reject` nếu có luật `reject`, `review` nếu có luật fail, còn lại `auto`.
  - `G_default`: `gate_decision` (luật + độ tin cậy trường + `over_limit` + nguồn ảnh).
- **Ghi sai** = hóa đơn có lỗi cài (`fault != "ok"`) hoặc trích xuất sai một trường tiền, MST, ký hiệu, số, ngày. **Silent error** = ghi sai mà quyết định là `auto`. Trích xuất lỗi (DomainError) tính là `reject`.
- **Truy hồi**: `servers/regulation.py` có hàm `rank(query, mode, n)` trả danh sách xếp hạng theo từng chế độ; `_search` dùng `rank(..., "R3r_hybrid_rerank")` nên hành vi tool không đổi. Metric: hit@1/3/5, MRR theo cặp (văn bản, Điều) đúng, tách theo loại câu hỏi. Chỉ R3r từ chối được (theo ngưỡng); R1–R3 báo tỉ lệ từ chối là `null`.
- **Quét ngưỡng** R3r: 0,3 → 0,9 bước 0,1; mỗi ngưỡng báo tỉ lệ câu trong phạm vi trả đúng Điều và tỉ lệ câu ngoài phạm vi bị từ chối.
- **Tập hỏi**: mở rộng `eval/regulation_questions.nd254.jsonl` lên ít nhất 50 câu, thêm trường `loai`: `a` tra một Khoản/Điều, `b` nhiều bước hoặc dẫn chiếu giữa văn bản (có `also_expected`), `d` ngoài phạm vi. Loại `c` (sửa đổi) chờ văn bản sửa đổi NĐ 254; loại câu theo ngày áp dụng chờ graph (mục 12.2).
- Sửa docstring `search_rules` (còn ghi NĐ 123/NĐ 70) thành NĐ 254/2026 và TT 91/2026.

## Không làm ở 4a

Langfuse experiment cho eval offline; G1/G3/G4; R0/R4/R5; sinh thêm ảnh hóa đơn; E3, E4, E5 và chạy đầu-cuối (phase 4b).

## Xong khi

- `python -m eval.run_eval invoices` và `python -m eval.run_eval rag` chạy hết trên dữ liệu thật, in bảng.
- Kết quả đưa vào README (EN, VI) và proposal (mục 9, Phụ lục B; cả `.md` và `.docx`); ngưỡng 0,7 được giữ hoặc đổi kèm số liệu.
