# Phase 4b: đánh giá có gọi LLM (E3 nhánh SQL, chạy đầu-cuối ghi sổ)

Ngày: 16/12/2026. Phần còn lại của phase 4 (mục 9 proposal) sau 4a.

## Mục tiêu

1. **E3** (mục 7.2): 50 câu hỏi tự do trên sổ demo `data/ledger_demo.db`, mỗi câu có SQL đáp án; so `S0_no_retry` (thử 1 lần) với `S1_retry` (tối đa 3 lần, mặc định). Metric: tỉ lệ đi đúng nhánh `gen_sql`, execution accuracy, số lần thử, mã lỗi, độ trễ.
2. **Đầu-cuối ghi sổ**: 100 lượt (50 XML, 50 PDF có lớp chữ, mỗi hóa đơn một lượt) với lệnh tiếng Việt xoay vòng trong 10 cách nói. Metric: intent đúng (`ghi_chung_tu`), task success theo trạng thái sổ cuối, ghi sai mà không hỏi, tỉ lệ phải duyệt, danh mục đúng so với nhãn, độ trễ.

## Quyết định

- **Cờ cấu hình** `sql_max_attempts: int = 3` trong `Settings` (`SQL_MAX_ATTEMPTS`), thay hằng `MAX_SQL` trong `agent/nodes.py`; S0 = 1, S1 = 3. Mục 7.2: mỗi chế độ là một cờ cấu hình.
- **Execution accuracy** (so kết quả, không so chuỗi SQL): số dòng bằng nhau; mỗi dòng đáp án phải nằm trong một dòng kết quả (đa tập giá trị, cho phép cột thừa như tên danh mục); số chuẩn hóa về số nguyên khi lệch dưới 0,5; câu có `ordered: true` so theo thứ tự dòng, còn lại ghép không theo thứ tự. Câu không vào nhánh `gen_sql` tính là sai.
- **Đọc trạng thái** sau mỗi lượt bằng `session.app.aget_state(...)` (intent, `sql`, `report`, `sql_attempts`) thay vì đổi `TurnResult`.
- **Ngày**: SQL đáp án dùng tham số `:month_start`… điền theo hôm nay như `scripts/smoke/smoke_qa.fill_params`.
- **Đầu-cuối chạy trên sổ tạm** (`eval/results/e2e-<giờ>/`: ledger, checkpoint, files), `shop_tax_id` = `SHOP_TAX_ID` của bộ sinh; chỉ mở server `invoice` và `ledger` (không nạp model RAG, đỡ RAM).
- **Người duyệt giả lập**: khi lượt dừng ở bước duyệt, duyệt nếu hóa đơn "sạch", từ chối nếu có lỗi; dừng ở bước hỏi lại (clarify) thì tính thất bại intent. "Sạch" tính lại bằng `validate` trên hóa đơn đúng với ngày hôm nay (nhãn sinh ngày 13/12 nên `future_date` có thể không còn ở tương lai).
- **Task success**: hóa đơn sạch → đúng một bút toán, tổng/trước thuế/thuế khớp nhãn; hóa đơn lỗi → không có bút toán. **Ghi sai mà không hỏi** = có bút toán cho hóa đơn lỗi mà lượt không dừng ở bước duyệt.
- **Hết quota** (`is_quota_error`): dừng, ghi kết quả phần đã chạy, đánh dấu `stopped: quota`. Có `--limit`.

## Không làm ở 4b

300 câu lệnh giọng nói, E4 (`H0`), E5, LLM-as-judge, pass^k (chạy một lần mỗi câu), Langfuse experiment (trace vẫn gửi nếu có khóa).

## Xong khi

`python -m eval.run_eval sql --modes S0_no_retry,S1_retry` và `python -m eval.run_eval e2e` chạy trên LLM thật, bảng kết quả vào README và proposal (mục 9, Phụ lục B, cả `.md` và `.docx`).
