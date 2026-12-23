# Trợ lý kế toán SMB

[English](README.md) · **Tiếng Việt**

### Ghi hóa đơn và hỏi sổ bằng tiếng Việt, qua agent LangGraph và các MCP server

**Agent giúp chủ cửa hàng nhỏ ghi hóa đơn GTGT (XML, PDF, ảnh chụp) vào sổ, hỏi số liệu trong sổ và tra quy định hóa đơn, thuế bằng câu tiếng Việt.**

Agent không tự ghi sổ khi chưa chắc: hóa đơn sai luật kế toán bị từ chối; hóa đơn có trường độ tin cậy thấp, vượt hạn mức hoặc đọc từ ảnh thì dừng chờ người duyệt (`/approve`, `/edit`, `/reject`). Số liệu trong câu trả lời lấy từ sổ qua tool, không do LLM tự nghĩ ra. Ảnh hóa đơn chỉ đọc bằng model chạy trên máy.

```mermaid
flowchart LR
    U[Người dùng<br/>agent.chat] --> A[Agent LangGraph<br/>parse_intent → extract → validate → gate → post<br/>qa_agent · gen_sql]
    A -->|stdio MCP| I[invoice-mcp<br/>extract_invoice, validate_invoice<br/>VLM Qwen2-VL-2B trên máy]
    A -->|stdio MCP| L[ledger-mcp<br/>add_entry, query_summary, run_report, …]
    A -->|stdio MCP| R[regulation-mcp<br/>search_rules: BM25 + vector + reranker]
    I --> F[(FileStore<br/>local hoặc Supabase)]
    L --> DB[(SQLite<br/>data/ledger.db)]
    R --> V[(FAISS<br/>data/rag)]
    A -.trace.-> LF[Langfuse]
```

Phạm vi và nguồn gốc thiết kế: proposal [`Proposal Trợ lý kế toán SMB bằng giọng nói + ảnh hóa đơn.md`](Proposal%20Trợ%20lý%20kế%20toán%20SMB%20bằng%20giọng%20nói%20+%20ảnh%20hóa%20đơn.md) và các spec theo phase trong [`docs/superpowers/specs/`](docs/superpowers/specs/).

## Tóm tắt dự án

**Video demo:** _(sẽ gắn link sau khi quay; kịch bản ở [`docs/video_script.md`](docs/video_script.md))_

**Bài toán.** Chủ cửa hàng nhỏ ở Việt Nam nhận hóa đơn GTGT dạng XML, PDF hoặc ảnh chụp, và phải giữ sổ theo Nghị định 254/2026 cùng các luật thuế. Họ hiếm khi có kế toán bên cạnh, mà một bút toán sai hay một câu trả lời sai về luật đều gây tốn tiền.

**Những gì đã làm.**
- **Agent có người duyệt** (LangGraph): đọc hóa đơn, kiểm 9 luật kế toán, chọn danh mục, và chỉ ghi sổ khi an toàn; nếu không thì dừng chờ `/approve`, `/edit` hoặc `/reject` (`interrupt` với checkpointer SQLite, nên lượt đang chờ không mất khi khởi động lại).
- **Ba MCP server** (stdio): `invoice-mcp` (đọc XML/PDF, và đọc ảnh bằng VLM chạy trên máy, Qwen2-VL-2B, nên ảnh hóa đơn không rời máy), `ledger-mcp` (các tool sổ SQLite), `regulation-mcp` (tra quy định).
- **RAG quy định trên 15 văn bản**: BM25 + vector bge-m3, gộp RRF, xếp lại bằng bge-reranker; liên kết sửa đổi giữa các nghị định; graph dẫn chiếu gửi kèm các Điều mà đoạn tìm được nhắc tới ("quy định tại Điều 23"); dòng "Căn cứ: …" do code viết từ các đoạn thật sự tìm được, không do LLM viết.
- **Hỏi bằng tiếng Việt**: agent ReAct trên các tool sổ chỉ đọc, cộng text-to-SQL cho câu hỏi tự do, có kiểm `sqlglot`, kết nối SQLite chỉ đọc, authorizer chỉ cho đọc hai view báo cáo, và bỏ phiếu trên 3 bản SQL.
- **Trang web và API**: backend FastAPI, trang Streamlit có chat, tải hóa đơn, thẻ duyệt và tab xem sổ. Trace Langfuse, log JSON, 651 test tự động.

**Kết quả** (chi tiết và từng lần đo ở [Đánh giá](#đánh-giá); LLM là model miễn phí qua gateway, nên số liệu có LLM là trung bình 3 lần chạy):

| Đo gì | Kết quả |
|---|---|
| Đọc hóa đơn, 200 hóa đơn giả lập | 8/8 trường đúng trên 200/200 XML và 200/200 PDF; 9 luật có precision và recall 1,0 |
| Ghi sổ từ đầu đến cuối, 100 hóa đơn qua agent thật | 100% hoàn thành, 0 hóa đơn bị ghi sai mà không qua duyệt, danh mục đúng 98% |
| Tìm quy định (hybrid + reranker), 43 câu một Điều | Điều đúng đứng đầu 95%, nằm trong top 5 100%; từ chối 8/8 câu ngoài phạm vi |
| Trả lời quy định, bộ câu kiểm riêng 41 câu × 3 lần | trích đúng Điều và không trích Điều ngoài kết quả: 98% câu một Điều, 75% câu liên văn bản, 89% câu theo ngày; từ chối 88% câu ngoài phạm vi |
| Câu hỏi sổ tự do, bộ 30 câu chưa thấy × 3 lần | kết quả khớp 78% khi bỏ phiếu 3 bản SQL (69% nếu không); đúng cả 3 lần 60% (47%) |
| Chọn nhánh xử lý, 191 câu × 3 lần | câu quy định 100%, câu hỏi sổ 98% |

**Cách làm.** Mỗi thay đổi đều được đo trước khi giữ lại: eval không dùng LLM cho từng bộ phận, eval có LLM chạy `--repeats 3` và tính pass^k, bộ câu kiểm riêng viết trước khi sửa, và những thay đổi không giúp được bỏ đi kèm ghi chép (ví dụ trả lời theo từng ý, và một luật chọn nhánh làm lệch câu khác). Mỗi thay đổi thiết kế được ghi kèm lý do ở Phụ lục B của proposal.

**Giới hạn.** Hóa đơn là dữ liệu giả lập, do chính dự án tạo ra cùng với bộ đọc, nên số liệu đọc hóa đơn là cận trên. Câu hỏi liên văn bản là loại yếu nhất. Nhập bằng giọng nói đang hoãn. Trang web không có đăng nhập, chỉ để chạy trên máy (xem [Giao diện web](#giao-diện-web)).

## Mục lục

- [Bắt đầu nhanh](#bắt-đầu-nhanh)
- [Cài đặt](#cài-đặt)
- [Cấu hình](#cấu-hình)
- [Giao diện web](#giao-diện-web)
- [Phiên làm việc](#phiên-làm-việc)
- [Tool của các MCP server](#tool-của-các-mcp-server)
- [Luồng ghi hóa đơn](#luồng-ghi-hóa-đơn)
- [Xử lý sự cố](#xử-lý-sự-cố)
- [Log và trace](#log-và-trace)
- [Đánh giá](#đánh-giá)
- [Kiểm thử](#kiểm-thử)
- [Cấu trúc dự án](#cấu-trúc-dự-án)
- [Trạng thái theo phase](#trạng-thái-theo-phase)
- [Bảo mật và dữ liệu](#bảo-mật-và-dữ-liệu)

## Bắt đầu nhanh

Windows PowerShell, Python 3.11. Chạy trong thư mục gốc repo.

```powershell
# 1. Cài một lần
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env        # rồi điền OPENAI_BASE_URL, OPENAI_API_KEY, OPENAI_MODEL

# 2. Tải model chạy trên máy (một lần) và nạp văn bản quy định vào chỉ mục RAG
.\.venv\Scripts\python -m scripts.download_models
.\.venv\Scripts\python ingest.py data/regulations/254_2026_ND-CP_713085.docx
.\.venv\Scripts\python ingest.py data/regulations/91_2026_TT-BTC_699151.docx

# 3. Tạo hóa đơn giả và sổ demo, rồi mở khung chat trên sổ demo
.\.venv\Scripts\python -m scripts.gen_invoices --n 200 --seed 0
.\.venv\Scripts\python -m scripts.seed_ledger
.\.venv\Scripts\python -m agent.chat --demo
```

Thử trong khung chat:

```text
> /file data/synth_invoices/xml/INV-0003.xml ghi sổ hóa đơn này
> /approve
> Tháng này chi bao nhiêu cho văn phòng phẩm?
> Chi quý này so với quý trước tăng bao nhiêu phần trăm?
> Hóa đơn điện tử phải lập khi nào?
> /thoat
```

Muốn dùng trên trình duyệt? Xem [Giao diện web](#giao-diện-web).

Lần đầu agent mở ba MCP server (khoảng 30 giây, `invoice-mcp` nạp sẵn thư viện đọc ảnh). Ảnh hóa đơn đầu tiên mất thêm khoảng 15 giây để nạp model.

## Cài đặt

Python 3.11, một virtualenv `.venv`. Mọi phiên bản cố định bằng `==` trong [`requirements.txt`](requirements.txt).

| Thành phần | Thư viện chính | Cần cho |
|---|---|---|
| Agent | `langgraph`, `langchain`, `langchain-mcp-adapters`, `langgraph-checkpoint-sqlite` | graph ghi sổ, `qa_agent`, lưu trạng thái chờ duyệt |
| MCP server | `mcp` (FastMCP) | ba server stdio |
| Hóa đơn | `defusedxml`, `pypdf`, `pdfplumber`, `pypdfium2`, `pillow` | đọc XML, PDF có lớp chữ, render PDF scan, ảnh |
| Đọc ảnh | `torch` (CUDA), `transformers`, `accelerate` | VLM Qwen2-VL-2B chạy trên máy |
| RAG | `faiss-cpu`, `rank-bm25`, `sentence-transformers` | `search_rules`: BM25 + bge-m3 + bge-reranker-v2-m3 |
| Hỏi tự do | `sqlglot` | kiểm câu SQL do LLM viết trước khi chạy |
| Lưu file | `supabase` | chỉ khi `FILE_STORE=supabase` |
| Trace | `langfuse` | tùy chọn |

**GPU.** Đọc ảnh cần GPU CUDA khoảng 5 GB VRAM (đo trên RTX 4050 Laptop 6 GB: 4,8 GB, khoảng 16 giây mỗi ảnh). Không có GPU thì XML và PDF có lớp chữ vẫn chạy bình thường; ảnh báo `VLM_UNAVAILABLE`.

**Model chạy trên máy.** `scripts.download_models` tải `VLM_MODEL` về cache HuggingFace. Lúc chạy, `invoice-mcp` chỉ đọc bản đã tải (`local_files_only`), không tải gì thêm.

## Cấu hình

`config.py` là nơi duy nhất đọc `.env`. Mẫu đầy đủ ở [`.env.example`](.env.example). Agent truyền cho từng server stdio đúng các biến server đó cần.

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL` | (trống) | **bắt buộc**: LLM qua giao diện chuẩn OpenAI, dùng cho intent, danh mục, `qa_agent`, `gen_sql` |
| `VLM_MODEL`, `VLM_DEVICE` | `Qwen/Qwen2-VL-2B-Instruct`, `cuda` | model đọc ảnh hóa đơn trên máy |
| `RAG_DEVICE` | (trống: thư viện tự chọn) | đặt `cpu` nếu đọc ảnh báo `VLM_UNAVAILABLE` do hết VRAM |
| `FILE_STORE` | `local` | `local` (`FILES_DIR`) hoặc `supabase` (mọi chứng từ XML, PDF, ảnh lưu trên cloud) |
| `FILES_DIR` | `data/files` | thư mục chứng từ khi `FILE_STORE=local`; tên file là sha256 |
| `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_BUCKET` | `invoices` | chỉ khi `FILE_STORE=supabase`; bucket phải private |
| `DATABASE_PATH`, `CHECKPOINT_PATH` | `data/ledger.db`, `data/checkpoints.db` | sổ và trạng thái graph (`--demo` dùng `data/ledger_demo.db`) |
| `VECTOR_STORE_DIR`, `EMBED_MODEL`, `RERANK_MODEL` | `data/rag`, `BAAI/bge-m3`, `BAAI/bge-reranker-v2-m3` | chỉ mục và model RAG |
| `RAG_MIN_SCORE`, `RAG_MAX_CHUNK_CHARS` | `0.7`, `1500` | ngưỡng điểm reranker, cỡ đoạn khi nạp |
| `CONF_MIN`, `AUTO_LIMIT_VND` | `0.85`, `5000000` | dưới ngưỡng tin cậy hoặc trên hạn mức thì dừng chờ duyệt |
| `MAX_FILE_MB`, `PDF_MAX_PAGES` | `10`, `5` | giới hạn file tải lên |
| `SHOP_TAX_ID` | (trống) | MST cửa hàng, cho luật `BUYER_INFO` |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` | (trống: tắt trace) | trace lên Langfuse |
| `LOG_DIR` | `logs` | log JSONL của agent và từng server |

## Giao diện web

Trang trên trình duyệt cho cùng agent: chat, tải hóa đơn, thẻ duyệt có nút bấm, và tab xem sổ. Cần làm trước các bước 1–2 ở [Bắt đầu nhanh](#bắt-đầu-nhanh) (`.env` có LLM, tải model, nạp văn bản quy định); muốn dùng sổ demo thì làm thêm bước 3 (`gen_invoices`, `seed_ledger`).

**1. Chạy backend** (cửa sổ terminal 1, để mở):

```powershell
.\.venv\Scripts\python api.py --demo     # sổ demo data/ledger_demo.db
.\.venv\Scripts\python api.py            # hoặc sổ thật data/ledger.db
```

Chờ đến khi in `Uvicorn running on http://127.0.0.1:8000` (khoảng 30–60 giây: khởi động ba MCP server và nạp model quy định). Kiểm tra: mở http://127.0.0.1:8000/health → `{"ok":true,...}`.

**2. Chạy trang** (cửa sổ terminal 2):

```powershell
.\.venv\Scripts\streamlit run demo_ui.py
```

Mở http://127.0.0.1:8501. Tiêu đề có `· sổ demo` khi backend chạy trên sổ demo.

**3. Sử dụng**

| Muốn | Làm |
|---|---|
| Hỏi về sổ hoặc quy định | Gõ vào ô dưới cùng, Enter: `Tháng này chi bao nhiêu theo danh mục?`, `Hóa đơn điện tử phải lập khi nào?` |
| Ghi một hóa đơn | Tab **Chat** → **Upload** file `.xml`, `.pdf`, `.jpg` hoặc `.png` (≤ 10 MB, ví dụ `data/synth_invoices/xml/INV-0003.xml`) → nút **Gửi <tên file>** (gửi câu "ghi hóa đơn này"), hoặc gõ câu lệnh riêng rồi Enter |
| Duyệt hóa đơn đang chờ | Khung vàng ghi lý do cần duyệt (`TOTAL_MATCH`, `over_limit`, `source:image`...). Sửa trường trong form (tiền viết `33.000.000`), chọn danh mục, rồi **Lưu bản sửa** (kiểm lại), **Duyệt** (ghi sổ) hoặc **Từ chối**. **Bỏ lượt** để bỏ lượt đang chờ |
| Trả lời câu hỏi lại | Khi agent hỏi lại (ví dụ bút toán nào), gõ câu trả lời vào ô |
| Xem sổ | Tab **Sổ**: 50 bút toán mới nhất, mới nhất ở trên; **Làm mới** để tải lại |

Dưới mỗi câu trả lời: các tool agent đã gọi, thời gian, và link trace Langfuse khi bật trace. Lịch sử chat chỉ nằm trong tab trình duyệt (mất khi tải lại trang); bút toán vẫn nằm trong sổ.

**Dừng:** Ctrl+C ở cả hai terminal.

Cả hai chỉ mở ở `127.0.0.1` (`.streamlit/config.toml`, `api.py`), và API từ chối POST gửi thẳng từ trang web trong trình duyệt: trang không có đăng nhập, đừng mở ra mạng. API ở địa chỉ khác: đặt `API_URL` trước khi `streamlit run`.

| Trang báo | Cách xử lý |
|---|---|
| `Chưa kết nối được api.py ở ...` | Backend chưa chạy hoặc đang nạp: làm bước 1, chờ `Uvicorn running`, tải lại trang |
| `LLM đã hết lượt gọi (429)` | Hết hạn mức LLM: chờ, hoặc đổi `OPENAI_*` trong `.env` rồi chạy lại `api.py` |
| `Server MCP đã dừng` | Một MCP server bị dừng: chạy lại `api.py` |
| `LLM trả lời không đúng dạng` | Model trả lời hai lần mà không theo đúng dạng yêu cầu (thường gặp khi sắp hết hạn mức): gửi lại sau ít phút; lặp lại thì kiểm tra hạn mức hoặc `OPENAI_MODEL` |
| `Lượt này không còn chờ gì` | Lượt duyệt đó đã được trả lời (bấm hai lần); gửi lượt mới |
| `[Errno 10048]` khi chạy `api.py` | Cổng 8000 đang bận: còn một `api.py` khác đang chạy |

### Chạy bằng Docker (một lệnh)

Chạy `api.py` và trang Streamlit trong một container, trên sổ demo. Cần Docker Desktop đang chạy, `.env` có LLM, và đã làm các bước 1–3 ở [Bắt đầu nhanh](#bắt-đầu-nhanh) (chỉ mục RAG trong `data/rag`, hóa đơn giả trong `data/synth_invoices`, model trong `%USERPROFILE%\.cache\huggingface`). Image chứa code, chỉ mục RAG và hóa đơn giả (hai thư mục duy nhất của `data/` mà `.dockerignore` cho vào); `.env` và model không nằm trong image. Sổ demo được tạo trong container lúc khởi động, nên `docker compose down` rồi `up` lại là có sổ demo mới, sổ thật `data/ledger.db` không bị đụng tới. Sau khi dựng lại `data/rag`, chạy kèm `--build` để image có chỉ mục mới.

```powershell
docker compose up --build                      # http://localhost:8501, chỉ máy này mở được
docker compose --profile public up --build     # thêm link công khai https://....trycloudflare.com
```

- Lần đầu build mất 10–20 phút (cài torch bản CUDA); các lần sau dùng lại. Khởi động mất khoảng 1 phút: trang chờ `api.py` sẵn sàng rồi mới mở.
- Link công khai: xem trong log, dòng có `trycloudflare.com` (`docker compose logs tunnel`). Đây là Cloudflare quick tunnel: không cần tài khoản, mỗi lần chạy có link mới, Cloudflare không cam kết thời gian sống. Đường hầm chạy trong container nên Windows Defender không chặn như `frpc` của Gradio.
- Trang Streamlit không có đăng nhập: ai có link công khai cũng dùng được. Container luôn chạy trên sổ demo và giới hạn 150 lượt hỏi mỗi ngày (`DEMO_MAX_TURNS_PER_DAY` trong `docker-compose.yml`). `api.py` chỉ nghe ở `127.0.0.1` bên trong container, không mở ra ngoài.
- `OPENAI_BASE_URL` trỏ tới `localhost` (gateway chạy trên máy) được tự đổi thành `host.docker.internal` trong container; gateway đó phải đang chạy.
- `gpus: all` cho đọc ảnh bằng VLM; máy không có GPU NVIDIA thì xóa dòng đó (đọc ảnh sẽ báo `VLM_UNAVAILABLE`). Model tìm quy định chạy CPU (`RAG_DEVICE=cpu`) để GPU 6 GB đủ cho VLM (4,7 GB). Ảnh đầu tiên sau mỗi lần khởi động chờ thêm khoảng 80 giây để nạp VLM từ thư mục model gắn vào; các ảnh sau 12–18 giây.
- Dừng: Ctrl+C, hoặc `docker compose down`.

### Triển khai lên Azure (Container Apps + Azure OpenAI)

Link HTTPS cố định, không phụ thuộc máy này. Agent vốn gọi được mọi endpoint tương thích OpenAI, nên dùng Azure OpenAI không cần sửa code, chỉ đổi `.env`:

```
OPENAI_BASE_URL=https://<resource>.openai.azure.com/openai/v1/
OPENAI_API_KEY=<key lấy trên Azure portal>
OPENAI_MODEL=<tên deployment>
```

`Dockerfile.azure` dựng image tự chứa cho Container Apps, nơi không có GPU và không gắn được thư mục của máy: torch bản CPU, `bge-m3` và `bge-reranker-v2-m3` nằm sẵn trong image (`HF_HUB_OFFLINE=1`), tắt tải ảnh lên (`ACCEPT_IMAGES=0`). Hóa đơn XML, PDF, câu hỏi sổ và câu hỏi quy định chạy như bản Docker. Cần Azure CLI (`az login`) và Docker Desktop:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\azure\deploy.ps1                 # build trên máy, đẩy lên ACR, tạo hoặc cập nhật app
powershell -ExecutionPolicy Bypass -File deploy\azure\deploy.ps1 -CloudBuild     # build trên Azure (az acr build)
```

- Script tạo resource group, Azure Container Registry (Basic), môi trường Container Apps và app (4 vCPU, 8 GiB, cổng 8501, HTTPS công khai), rồi in link. Sửa code xong chạy lại script là cập nhật.
- API key được lưu dạng secret của Container Apps (`secretref:openai-key`), không phải biến môi trường thường. Base URL trỏ về `localhost` bị từ chối: Azure không gọi được gateway trên máy này.
- Số bản chạy: tối đa 1, vì sổ và trạng thái hội thoại là file SQLite trong container (mất khi container khởi động lại). Tối thiểu 0, nên app tắt khi không ai dùng và lúc đó không tốn tiền; lượt mở đầu sau đó chờ 2–3 phút để nạp model.
- Trang không có đăng nhập; giới hạn 150 câu hỏi mỗi ngày (`DEMO_MAX_TURNS_PER_DAY`), như bản Docker.
- Đã chạy thử chính image này trên máy, không GPU, không gắn thư mục: trang lên sau khoảng 60 giây, không gọi Hugging Face hub, câu hỏi quy định trả lời đúng kèm căn cứ (câu đầu 65 giây vì nạp model), hóa đơn XML được đưa sang bước duyệt. RAM dưới 2 GiB; với 2 CPU một câu hỏi quy định mất 150 giây, nên chọn 4 vCPU. Chưa chạy trên chính Azure.

### Bản demo công khai (Hugging Face Spaces)

Để gửi link cho người khác dùng thử mà họ không cần cài gì. Trang dùng Gradio (`demo_gradio.py`, cùng tính năng với `demo_ui.py`) vì Hugging Face chỉ cho tài khoản miễn phí chạy Space Gradio trên phần cứng **ZeroGPU**; Space Docker hay Gradio trên CPU cần gói PRO. Trên Space, `demo_gradio.py` tự làm mới sổ demo, tải bge-m3 và bge-reranker, rồi chạy `api.py --demo` ở `127.0.0.1` bên trong; người ngoài chỉ thấy trang Gradio. Tìm quy định chạy trên CPU; ZeroGPU chỉ cấp GPU cho hàm có `@spaces.GPU` trong tiến trình chính, còn các MCP server là tiến trình con, nên không đọc ảnh.

| Biến | Đặt ở | Tác dụng |
|---|---|---|
| `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL` | Secrets của Space | LLM. Nên dùng key riêng có trần chi phí, không dùng key cá nhân |
| `DEMO_ACCESS_CODE` | Secrets của Space | Trang hỏi mã này trước khi cho dùng (mọi hàm xử lý đều kiểm, không chỉ ẩn giao diện); để trống = không hỏi |
| `DEMO_MAX_TURNS_PER_DAY` | mặc định 150 trên Space (`SPACE_DEFAULTS` trong `demo_gradio.py`) | Số lượt hỏi tối đa mỗi ngày cho mọi người cộng lại; quá thì báo hết lượt |
| `ACCEPT_IMAGES`, `SAMPLES_DIR`, `SHOP_TAX_ID`, `RAG_DEVICE` | như trên | Ẩn tải ảnh; mục "Hóa đơn mẫu"; mã số thuế cửa hàng giả; model tìm kiếm chạy CPU |

**Thử trên máy trước:** chạy `api.py --demo` như ở trên, rồi

```powershell
$env:DEMO_ACCESS_CODE="thu123"; $env:ACCEPT_IMAGES="0"; $env:SAMPLES_DIR="dist/hf_space/samples"
.\.venv\Scripts\python demo_gradio.py          # http://127.0.0.1:7860
```

**1. Tạo thư mục để đưa lên** (sau khi commit, vì script lấy code từ `HEAD`):

```powershell
.\.venv\Scripts\python -m scripts.gen_invoices --n 12 --seed 7 --out data/video_invoices   # hóa đơn mẫu, một lần
.\.venv\Scripts\python -m scripts.build_space                                                # -> dist/hf_space (~28 MB)
```

Thư mục gồm code đã commit (`git archive HEAD`, nên không bao giờ có `.env`), trang giới thiệu Space từ `deploy/hf_space/README.md` (khai báo `sdk: gradio`, `app_file: demo_gradio.py`), chỉ mục RAG đã build (`data/rag`, bỏ bản sao lưu), 200 hóa đơn giả để nạp sổ demo (chỉ hóa đơn sạch được ghi), và 6 hóa đơn mẫu (hợp lệ, sai tổng tiền, vượt hạn mức, sai mã số người mua, PDF hợp lệ, PDF sai tiền thuế).

**2. Tạo Space** trên huggingface.co → New Space → SDK **Gradio**, phần cứng **ZeroGPU**. Trong Settings → Variables and secrets thêm bốn secret ở bảng trên.

**3. Đưa lên:**

```powershell
.\.venv\Scripts\hf auth login                       # token quyền write, tạo ở huggingface.co/settings/tokens
.\.venv\Scripts\hf upload <user>/<space> dist/hf_space . --repo-type space
```

Lần build đầu cài `requirements.txt` (vài phút). Mỗi lần khởi động, Space tải khoảng 4,5 GB model rồi mới mở trang (3–5 phút). Space ngủ sau một thời gian không ai dùng. Các lượt chạy lần lượt (một phiên MCP), nên khi hai người cùng dùng, người sau phải chờ. Nếu Space báo lỗi lúc khởi động, xem tab Logs; nguyên nhân hay gặp là phiên bản Python hoặc torch mà ZeroGPU không hỗ trợ (đổi `python_version` trong `deploy/hf_space/README.md`).

### Link công khai từ máy mình (Gradio share)

Không cần Hugging Face: chạy trang Gradio trên máy mình và để Gradio tạo link công khai `https://....gradio.live` qua máy chủ trung gian của Gradio. Miễn phí, dùng GPU của máy nên nhanh hơn Space và đọc được ảnh. Đổi lại, máy phải bật suốt thời gian chia sẻ, mỗi lần chạy lại có link mới, và Gradio chỉ giữ link tối đa 1 tuần (không đảm bảo). Không cần sửa code: `GRADIO_SHARE=True` là biến môi trường Gradio tự đọc.

```powershell
# Cửa sổ 1: backend trên sổ demo, có trần lượt hỏi
$env:DEMO_MAX_TURNS_PER_DAY="150"; .\.venv\Scripts\python api.py --demo

# Cửa sổ 2: trang Gradio với link công khai
$env:DEMO_ACCESS_CODE="<mã>"; $env:SAMPLES_DIR="dist/hf_space/samples"; $env:GRADIO_SHARE="True"
.\.venv\Scripts\python demo_gradio.py        # in ra: Running on public URL: https://....gradio.live
```

- Chỉ trang Gradio ra ngoài; `api.py` vẫn nghe ở `127.0.0.1`. Mọi hàm xử lý của trang đều kiểm mã truy cập.
- Luôn chạy `api.py --demo` để người ngoài chỉ chạm vào sổ giả, và đặt `DEMO_MAX_TURNS_PER_DAY` ở cửa sổ 1 (trần lượt nằm trong `api.py`).
- `SAMPLES_DIR` cần `dist/hf_space/samples` do `scripts.build_space` tạo (bước 1 ở trên); bỏ biến này thì trang không có mục hóa đơn mẫu.
- Dữ liệu đi qua máy chủ trung gian của Gradio: chỉ dùng hóa đơn giả.
- Lần đầu Gradio tải chương trình tạo đường hầm (`frpc`); nếu báo `Could not create share link`, kiểm tra Windows Defender hoặc mạng.
- Đặt Windows không ngủ khi cắm sạc trong thời gian gửi hồ sơ; khởi động lại máy thì gửi lại link mới.

## Phiên làm việc

```powershell
.\.venv\Scripts\python -m agent.chat            # sổ thật data/ledger.db
.\.venv\Scripts\python -m agent.chat --demo     # sổ demo data/ledger_demo.db
```

| Lệnh | Làm gì |
|---|---|
| `/file <đường dẫn> [câu lệnh]` | ghi một hóa đơn `.xml`, `.pdf`, `.jpg`, `.jpeg`, `.png` |
| `/approve` | duyệt hóa đơn đang chờ, ghi sổ |
| `/edit KEY=VALUE ...` | sửa trường trước khi duyệt, ví dụ `/edit invoice_date=2026-11-25 category=van_phong_pham` |
| `/reject` | bỏ hóa đơn đang chờ |
| `/huy` | bỏ lượt đang chờ |
| `/thoat` | thoát |

Câu thường (không có `/`) đi qua `parse_intent`, chia theo ý định:

| Intent | Ví dụ | Nhánh |
|---|---|---|
| `ghi_chung_tu` | (kèm `/file`) "ghi sổ hóa đơn này" | extract → validate → gate → post |
| `sua_ban_ghi` | "đổi bút toán 12 sang văn phòng phẩm" | `update_entry` (chỉ đổi danh mục) |
| `truy_van_tong_hop` | "Tháng này chi bao nhiêu cho văn phòng phẩm?", "Danh mục nào chi nhiều nhất năm nay?" | `qa_agent` → `query_summary`, `list_entries` |
| `truy_van_tu_do` | "Chi quý 3 so với quý 2?", "Mặt hàng nào mua nhiều nhất?" | `gen_sql` → `run_report` (tối đa 3 lần) → `answer_report` |
| `hoi_quy_dinh` | "Hóa đơn điện tử phải lập khi nào?" | `qa_agent` → `search_rules`, trích nguồn điều, khoản |
| `huy_thao_tac`, `ngoai_pham_vi` | "thôi", "thời tiết hôm nay" | trả lời ngắn |

Mỗi câu trả lời in kèm thời gian và link trace (khi bật Langfuse).

## Tool của các MCP server

Mỗi server là một tiến trình FastMCP stdio, agent mở cả ba lúc khởi động và giữ mở cả phiên.

| Server | Tool |
|---|---|
| `invoice-mcp` ([`servers/invoice.py`](servers/invoice.py)) | `extract_invoice(file_uri)`: XML → PDF có lớp chữ → PDF scan (trang 1) / ảnh qua VLM; `validate_invoice(invoice)`: 9 luật kế toán |
| `ledger-mcp` ([`servers/ledger.py`](servers/ledger.py)) | `add_entry`, `update_entry` (idempotency key, khóa phiên bản), `list_entries`, `query_summary`, `run_report` (SQL chỉ đọc trên view), `report_schema`, `list_categories` |
| `regulation-mcp` ([`servers/regulation.py`](servers/regulation.py)) | `search_rules(query, top_k)`: BM25 + vector, gộp RRF, rerank; mỗi kết quả có văn bản, điều, khoản, quan hệ sửa đổi |

**Luật kiểm tra hóa đơn** ([`core/accounting_rules.py`](core/accounting_rules.py)): `TOTAL_UNREADABLE` (từ chối), `LINE_AMOUNT`, `TOTAL_MATCH`, `VAT_MATCH`, `VAT_RATE_VALID`, `TAX_ID_FORMAT`, `DATE_RANGE`, `REQUIRED_FIELDS`, `BUYER_INFO`.

**Mã lỗi tool:** `FILE_NOT_ALLOWED`, `FILE_TOO_LARGE`, `UNREADABLE`, `VLM_UNAVAILABLE`, `SQL_PARSE`, `SQL_REJECTED`, `SQL_ERROR`, `SQL_TIMEOUT`, `REPORT_DB_UNSUPPORTED`.

## Luồng ghi hóa đơn

1. `/file` lưu file vào FileStore (tên = sha256), agent chỉ chuyển URI.
2. `extract_invoice` xác định định dạng bằng magic bytes, không tin đuôi file. PDF không có lớp chữ và ảnh JPEG/PNG đi qua VLM; ảnh quá 40 triệu điểm ảnh bị chặn trước khi giải nén.
3. `validate_invoice` chạy 9 luật. Sai luật mức từ chối thì dừng.
4. `gate` quyết định tự ghi hay chờ duyệt. Lý do chờ duyệt: luật mức review, `low_conf:<trường>`, `over_limit`, và **`source:image`: hóa đơn đọc từ ảnh hoặc PDF scan luôn chờ duyệt**, vì model 2B có thể đọc sai (đo: ký hiệu đúng 9/10).
5. `/approve` → `add_entry` ghi sổ cùng lý do và người duyệt.

## Xử lý sự cố

| Triệu chứng | Nguyên nhân và cách sửa |
|---|---|
| `VLM_UNAVAILABLE` khi gửi ảnh | Chưa tải model (`python -m scripts.download_models`), không có CUDA, hoặc hết VRAM: đặt `RAG_DEVICE=cpu` để model RAG nhường GPU |
| `UNREADABLE` với ảnh | Ảnh hỏng, không phải JPEG/PNG thật, hoặc model không đọc được MST, ký hiệu, số, tổng tiền: chụp lại rõ hơn |
| Ảnh ghi sai ngày hoặc ký hiệu | Sửa trước khi duyệt: `/edit invoice_date=YYYY-MM-DD invoice_symbol=1C26TAA` |
| `Chưa có sổ demo` | Chạy `python -m scripts.seed_ledger` |
| Hỏi quy định không ra kết quả | Chưa nạp văn bản: `python ingest.py <file .docx>` |
| Server treo khi gọi tool đầu tiên (Windows) | Thư viện C (numpy, torch) nạp giữa lúc server stdio đang chạy sẽ treo; `invoice-mcp` đã nạp sẵn trước khi phục vụ. Thêm import nặng vào server khác thì làm tương tự |
| Lỗi LLM khi hỏi | Kiểm endpoint: `python -m scripts.check_llm` (chỉ gửi câu mẫu) |

## Log và trace

- Log JSONL trong `LOG_DIR`: `agent.jsonl`, `invoice-mcp.jsonl`, `ledger-mcp.jsonl`, `regulation-mcp.jsonl`. Mỗi lượt có `turn_id`, `thread_id`; mỗi tool có `tool_start`/`tool_end` và thời gian.
- Trace Langfuse khi đặt `LANGFUSE_*`. MST và số điện thoại được che trước khi gửi.
- Các script trong `scripts/smoke/` gửi trace vào môi trường Langfuse `smoke`; trang web, chat và CLI gửi vào `default`. Chọn `default` ở bộ lọc Environment của Langfuse để chỉ xem trace dùng thật. `smoke_qa` dùng file checkpoint riêng `data/checkpoints_smoke.db`.
- Không log nội dung model đọc từ ảnh (có MST, tên, số tiền); chỉ ghi độ dài và thời gian.

## Đánh giá

**Đọc nhanh: phần nào dùng LLM.** Cột "Dùng LLM" ở các bảng bên dưới theo quy ước này.

| Loại | Gồm | Kết quả có lặp lại được không | Đọc số thế nào |
|---|---|---|---|
| **Không dùng LLM** | `eval.run_eval invoices`, `eval.run_eval rag` (E1), `scripts.check_rag` | Có: cùng đầu vào luôn ra cùng kết quả, chạy một lần là đủ | Chất lượng của một bộ phận (bộ đọc hóa đơn, luật kiểm tra, bộ tìm kiếm), không phải của câu trả lời cuối |
| **Dùng LLM qua API** (`LLM_MODEL`) | `eval.run_eval sql` (E3), `eval.run_eval e2e`, `eval.run_eval qa`, `eval.run_eval route`, `scripts.smoke.smoke_qa` | Không: model là model suy luận, `temperature=0` vẫn sinh khác nhau mỗi lần | Một lần chạy chỉ là một mẫu (30 câu có thể lệch 3–4 câu); chạy `--repeats 3`, đọc trung bình, pass^k (đúng mọi lần) và pass@k (đúng ít nhất một lần) |
| **Dùng model chạy trên máy** (VLM đọc ảnh, ASR, OCR) | `tests/test_vlm_it.py`, `eval.run_eval invoices --images`, `scripts/measure_wer.py`, `scripts/compare_ocr.py` | Gần như có, nhưng phụ thuộc GPU và phiên bản model | Chất lượng đọc ảnh hoặc giọng nói, tách riêng khỏi LLM |

Với câu hỏi quy định, LLM chen vào ba chỗ mà E1 không đo: chọn nhánh (`parse_intent` có đưa câu sang `hoi_quy_dinh` không), viết câu tìm kiếm gửi `search_rules` (và gọi mấy lần), viết câu trả lời (dẫn Điều nào). E1 đưa nguyên câu hỏi gốc vào bộ tìm kiếm, nên số E1 là chất lượng bộ tìm kiếm khi câu tìm kiếm tốt; `eval.run_eval qa` đo hành vi thật của agent. So `retr_recall` của `qa` (câu tìm kiếm do agent viết) với số E1 (câu hỏi gốc) để biết LLM giúp hay làm hại bước tìm kiếm; so `retr_recall` với `cite_recall` để biết câu trả lời bỏ sót gì đã tìm được.

Từ 18/12/2026 mỗi file `eval/results/*.json` có trường `uses_llm`; các file trong `eval/baselines/` ghi trước ngày này thì xem cột "Dùng LLM" ở các bảng dưới.

| Đo | Dùng LLM | Lệnh |
|---|---|---|
| Đọc ảnh hóa đơn bằng VLM (10 ảnh giả, ngưỡng MST/số/tiền ≥ 9/10, ngày ≥ 8/10, ≤ 20 s/ảnh) | Model trên máy (VLM), không gọi LLM qua API | `$env:RUN_VLM_IT=1; .\.venv\Scripts\python -m pytest tests/test_vlm_it.py -s` |
| Hỏi sổ với LLM thật (đúng tool, số khớp SQL) | **Có** | `python -m scripts.smoke.smoke_qa` |
| RAG quy định | Không | `python -m scripts.check_rag --questions eval/regulation_questions.nd254.jsonl` |
| WER giọng nói, so sánh OCR/VLM | Model trên máy (ASR, OCR, VLM), không gọi LLM qua API | `scripts/measure_wer.py`, `scripts/compare_ocr.py`, runbook [`notebooks/asr_ocr_compare.md`](notebooks/asr_ocr_compare.md) |
| FileStore Supabase | Không | `python -m scripts.smoke.smoke_supabase` (một hóa đơn giả MST 99…) |

Kết quả đọc ảnh (RTX 4050 6 GB, Qwen2-VL-2B bf16): MST, số, trước thuế, thuế, tổng, ngày 10/10; ký hiệu 9/10; 16 giây mỗi ảnh. Trên 200 ảnh làm từ PDF của bộ hóa đơn giả (`python -m scripts.measure_vlm_photos --read`, khoảng 20 giây mỗi ảnh; chấm lại không có `--read` thì không cần GPU): số hóa đơn 198/200, ngày 200, thuế và tổng 199, trước thuế 189, ký hiệu 171. Model hay chép MST người mua sang ô người bán; parser khi đó để trống MST người bán cho người duyệt điền (sai mà không để trống: 97 → 2 trên 200). Tên đọc kém (tên người bán đúng nguyên văn 60/200), nên ảnh nào cũng qua người duyệt. Bảng so sánh model ở [`notebooks/asr_ocr_compare.md`](notebooks/asr_ocr_compare.md).

### Không dùng LLM: đo từng bộ phận, kết quả lặp lại được (phase 4a)

```powershell
.\.venv\Scripts\python -m eval.run_eval invoices   # 200 hóa đơn giả, XML và PDF có lớp chữ
.\.venv\Scripts\python -m eval.run_eval rag        # 57 câu hỏi quy định, 4 chế độ truy hồi
```

Mỗi lần chạy in bảng Markdown và ghi `eval/results/<tên>-<giờ>.json` (không commit). Kết quả ngày 16/12/2026:

**Hóa đơn** (`data/synth_invoices`, 200 hóa đơn, 97 hóa đơn có một lỗi cài sẵn). Trích xuất: đúng cả 8 trường được so trên 200/200 XML và 200/200 PDF. Chín luật A.4: precision và recall bằng 1,0 với mọi luật có bắt lỗi. Cổng ghi sổ:

| Chế độ gate | Ghi sai mà không hỏi | Phải duyệt |
|---|---|---|
| `G0_no_hitl` (luôn ghi) | 48,5% | 0% |
| `G2_rules` (chỉ luật A.4) | 0% | 48,5% |
| `G_default` (luật + độ tin cậy trường + hạn mức tiền + ảnh) | 0% | 74,5% |

26% chênh thêm ở `G_default` là 52 hóa đơn không lỗi nhưng vượt hạn mức tự ghi 5.000.000 đồng. Gate đo với độ tin cậy danh mục 1,0 (không gọi LLM). Hóa đơn giả và bộ đọc cùng do dự án làm ra, nên các số này là mức trần, không phải kết quả trên hóa đơn thật.

**Truy hồi quy định** (`eval/regulation_questions.nd254.jsonl`: 43 câu tra một Điều `a`, 6 câu cần hai văn bản `b` có thêm Điều thứ hai, 8 câu ngoài phạm vi `d`):

| Chế độ | a hit@1 | a hit@5 | a MRR | b hit@1 | b đủ hai Điều trong top 5 | d từ chối |
|---|---|---|---|---|---|---|
| `R1_bm25` | 0,81 | 0,98 | 0,89 | 0,17 | 0,33 | – |
| `R2_dense` | 0,88 | 1,00 | 0,93 | 0,67 | 0,67 | – |
| `R3_hybrid` | 0,81 | 1,00 | 0,90 | 0,33 | 0,67 | – |
| `R3r_hybrid_rerank` (`search_rules` dùng) | 0,95 | 1,00 | 0,98 | 0,50 | 0,67 | 1,00 |

`RAG_MIN_SCORE` giữ 0,7: điểm reranker tách thành hai cụm, khoảng 0,99 và dưới 0,06, nên mọi ngưỡng từ 0,3 đến 0,9 đều giữ 98% câu trong phạm vi và từ chối cả 8 câu ngoài phạm vi. 8 câu này xa chủ đề hóa đơn (giao thông, lương, hộ chiếu); còn thiếu câu gần chủ đề mà nghị định không quy định. Loại `b` (6 câu) là điểm yếu: truy hồi theo graph (mục 12.2 của proposal) nhắm vào loại này.

**Graph quy định và `R4_graphrag` (18/12/2026, không dùng LLM).** `core/reg_graph.py` dựng graph từ chỉ mục bằng parser: 6 văn bản, 73 Điều, 409 Khoản; 107 cạnh dẫn chiếu (39 từ TT 91 sang NĐ 254), 6 cạnh thay thế. `R4_graphrag` lấy ứng viên hybrid, thêm các Khoản cách một dẫn chiếu của 10 ứng viên đầu, rồi rerank. Bộ câu thêm `eval/regulation_questions.nd254_b.jsonl`: 18 câu `b` (11 có dẫn chiếu giữa hai Điều, 7 chỉ cùng chủ đề) và 6 câu theo ngày áp dụng. Kết quả gốc: `eval/baselines/rag-r4-nd254-20261218-0115.json`, `eval/baselines/rag-r4-nd254b-20261218-0027.json`.

| Bộ câu | Chế độ | a hit@1 | a MRR | b hit@1 | b đủ các Điều trong top 5 | theo ngày hit@1 |
|---|---|---|---|---|---|---|
| cũ (57 câu) | `R3r_hybrid_rerank` | 0,95 | 0,98 | 0,50 | 0,67 | – |
| cũ (57 câu) | `R4_graphrag` | 0,95 | 0,98 | 0,50 | 0,67 | – |
| mới (24 câu) | `R3r_hybrid_rerank` | – | – | 0,72 | 0,78 | 1,00 |
| mới (24 câu) | `R4_graphrag` | – | – | 0,72 | 0,78 | 1,00 |

- R4 không đổi kết quả: top 5 giống R3r ở 80/81 câu; câu còn lại (q20, ngoài phạm vi) chỉ khác ở vị trí 5. Không làm hại loại `a`, nên không cần bộ định tuyến; cũng không giúp loại `b`, nên `search_rules` vẫn dùng R3r.
- Lý do: R4 thêm 1–9 Khoản mỗi câu, nhưng reranker xếp chúng từ hạng 11 trở xuống. Với kho 2 văn bản, 409 đoạn, Điều cần tìm đã nằm sẵn trong khoảng 30 ứng viên hybrid; câu `b` trượt vì reranker xếp Điều thứ hai ở hạng 6–12, không phải vì thiếu ứng viên.
- Câu `b` mới được viết khi đã biết các dẫn chiếu và nêu rõ cả hai ý cần tìm, nên dễ hơn câu thật. 6 câu theo ngày chưa phân biệt được chế độ nào vì kho chỉ có văn bản còn hiệu lực.
- Graph trên kho này có ích ở chỗ khác: gắn nội dung Khoản được dẫn chiếu vào kết quả trả về thay vì để nó tranh hạng, và chọn văn bản theo ngày áp dụng khi kho có cả văn bản đã hết hiệu lực.

### Dùng LLM: đo cả agent, kết quả thay đổi giữa các lần chạy (phase 4b)

```powershell
$env:LOG_STDERR_LEVEL="WARNING"
.\.venv\Scripts\python -m eval.run_eval sql   # 50 câu hỏi tự do trên sổ demo, S0_no_retry so với S1_retry
.\.venv\Scripts\python -m eval.run_eval e2e   # 100 lượt ghi sổ trên sổ tạm, người duyệt giả lập
.\.venv\Scripts\python -m eval.run_eval sql --questions eval/sql_questions.holdout.jsonl --repeats 3   # mỗi câu 3 lần: pass^k, pass@k
.\.venv\Scripts\python -m eval.run_eval qa --repeats 3   # câu trả lời cho 81 câu hỏi quy định E1: trích dẫn đúng, có căn cứ, từ chối
.\.venv\Scripts\python -m eval.run_eval route --repeats 3   # chỉ bước chọn nhánh, trên câu quy định và câu hỏi sổ
```

Bộ câu kiểm tra thứ hai `eval/sql_questions.holdout2.jsonl` (30 câu) được để dành đến lần đo self-consistency bên dưới, là lần dùng đầu tiên; từ đó nó không còn là bộ chưa xem.

Mỗi câu xong được ghi ngay vào file `*.partial.jsonl`, nên lần chạy bị dừng giữa chừng vẫn giữ phần đã đo. Các lần chạy ngày 17/12/2026, model `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`, mỗi câu chạy một lần. "Trước" là lần chạy đầu; "sau" là lần chạy sau ba sửa prompt; "sau vòng 2" là lần chạy sau sửa câu mặt hàng và phân loại danh mục (bên dưới). Kết quả gốc lưu ở `eval/baselines/` (trước: `sql-20261217-0209.rescored.json`, `e2e-20261217-0225.json`; sau: `sql-20261217-0353.json`, `e2e-20261217-0301.json`; sau vòng 2: `sql-20261217-1308.json`, `e2e-20261217-1209.json`).

**Câu hỏi tự do (E3, `eval/sql_questions.jsonl`)**

"Kết quả khớp" so kết quả SQL của agent với đáp án. "Câu trả lời đủ số liệu" kiểm tra văn bản trả lời, bất kể đi nhánh nào (`gen_sql` hay `qa_agent`).

| Chế độ | Vào nhánh `gen_sql` | Kết quả khớp (cả 50) | Kết quả khớp (câu vào nhánh SQL) | Câu trả lời đủ số liệu | Thời gian TB / p95 |
|---|---|---|---|---|---|
| `S0_no_retry` trước | 52% | 30% | 58% | 50% | 36 s / 83 s |
| `S1_retry` trước | 44% | 28% | 64% | 52% | 38 s / 123 s |
| `S0_no_retry` sau | 84% | 66% | 79% | 70% | 32 s / 65 s |
| `S1_retry` sau | 82% | 60% | 73% | 66% | 31 s / 78 s |
| `S0_no_retry` sau vòng 2 | 82% | 74% | 90% | 74% | 32 s / 62 s |
| `S1_retry` sau vòng 2 | 82% | 72% | 88% | 74% | 39 s / 127 s |
| `S0_no_retry` sau vòng 3 | 90% | 76% | 84% | 82% | 39 s / 72 s |
| `S1_retry` sau vòng 3 | 86% | 80% | 93% | 80% | 32 s / 90 s |

Ba sửa:
1. `parse_intent.md`: đếm theo điều kiện, trung bình, top N, hóa đơn lớn nhất/nhỏ nhất và ngưỡng tiền đi vào `truy_van_tu_do`. Trước đó cả 10 câu đếm/xếp hạng đi sang `qa_agent`; sau sửa 7–9 câu vào `gen_sql` và khớp.
2. `gen_sql.md`: lọc tên mặt hàng và nhà cung cấp bằng `LIKE '%từ khóa%'` (trước đó model dùng `=` với chữ thường nên không ra dòng nào); câu hỏi về mặt hàng dùng `v_invoice_items` và đếm theo tên hàng, không đếm hóa đơn.
3. `gen_sql.md`: cột tỉ lệ giữ giá trị 0..1, không `ROUND` (làm tròn biến 0,37 thành 0).

- Thử lại vẫn không giúp: trên 39 câu cả hai chế độ đều vào nhánh SQL, S0 khớp 31, S1 khớp 29; 6 câu hai chế độ cho kết quả khác nhau chia đều 3/3, tức là nhiễu giữa các lần chạy.
- Sau ba sửa đó, câu về mặt hàng chỉ khớp 5/13: tính tổng theo mặt hàng mà không `GROUP BY`, nối mặt hàng với hóa đơn nên tiền hóa đơn bị cộng lặp theo số dòng hàng, dùng `COUNT` khi câu hỏi hỏi số lượng.

Vòng sửa 2:
4. `gen_sql.md`: câu mặt hàng chỉ đọc `v_invoice_items` (view đã có ngày, danh mục, nhà cung cấp); tiền mặt hàng là `SUM(amount)`, số lượng là `SUM(quantity)`; xếp hạng, đếm, so ngưỡng theo mặt hàng thì `GROUP BY description`, ngưỡng đặt trong `HAVING`; không `JOIN` `v_entries` với `v_invoice_items` (cộng lặp tiền); câu nêu danh mục lọc `category = 'mã'`, không `LIKE` tên danh mục.
5. `classify.md`: mô tả ngắn từng danh mục hay nhầm: văn phòng phẩm là đồ dùng văn phòng tự dùng, kể cả khi người bán là công ty thiết bị văn phòng; hàng hóa mua vào là hàng để bán lại; thuê mặt bằng gồm tiền thuê và các phí đi theo chỗ thuê, hóa đơn của công ty bất động sản/quản lý tòa nhà không phải dịch vụ khác. Ví dụ trong prompt (sổ tay, bìa hồ sơ, phí gửi xe...) không trùng tên hàng trong bộ hóa đơn eval.

- Câu mặt hàng khớp 5/13 → 7–8/13; số câu SQL nối hai view giảm từ 14 (tính cả hai chế độ) xuống 0. Câu vào nhánh SQL khớp 79%/73% → 90%/88%.
- Thử lại vẫn không giúp: trên 40 câu cả hai chế độ đều vào nhánh SQL, S0 khớp 36, S1 khớp 35.
- Còn lại: câu s11 (thuê mặt bằng chiếm bao nhiêu phần trăm) giờ lọc sai mã `van_phong_pham` ở cả hai chế độ và vẫn `ROUND` tỉ lệ; câu "bao nhiêu dòng hóa đơn có tiền nước" lọc theo danh mục thay vì tên hàng; mỗi chế độ vẫn có 9 câu không vào nhánh SQL (đi `qa_agent`, bị hiểu là hỏi quy định, hoặc không hiểu khoảng thời gian như "6 tháng cuối năm 2026"); trong đó có 3 câu mặt hàng (mực in, phí bốc xếp, tư vấn thuế) bị `parse_intent` đưa sang `truy_van_tong_hop`, nên phần còn lại của câu mặt hàng là lỗi định tuyến chứ không còn là lỗi SQL.
- Các luật (cả hai vòng) được viết từ chính lỗi của bộ câu hỏi này và chưa có bộ câu hỏi riêng để kiểm tra, nên số "sau" có thể cao hơn thực tế. Ví dụ trong prompt được chọn để không trùng câu nào trong bộ eval. Mỗi câu chỉ chạy một lần, nên chênh lệch vài điểm % có thể chỉ là nhiễu.
- Sửa bộ chấm: báo cáo đầu tính "tỉ lệ không nhân 100" là lỗi của model, nhưng `gen_sql.md` yêu cầu tỉ lệ từ 0 đến 1. `result_match` giờ chấp nhận giá trị 0..1 cho đáp án phần trăm; chấm lại lần chạy đầu không đổi kết quả (hai câu tỉ lệ sai vì bị làm tròn thành 0).

**Bộ câu kiểm tra riêng (`eval/sql_questions.holdout.jsonl`, 30 câu) và vòng sửa 3**

30 câu mới, cùng 5 loại như bộ cũ nhưng khác kỳ, mặt hàng, nhà cung cấp và cách hỏi, viết sau vòng 2. Lỗi của bộ này không được dùng để viết luật: vòng 3 chỉ sửa theo lỗi còn lại của bộ cũ, bộ này chỉ để đo. Ngoại lệ cần biết: câu h21 ("6 tháng đầu năm 2026") được viết khi đã biết bộ hiểu khoảng thời gian chưa đọc được "6 tháng cuối năm" (s09 của bộ cũ). Kết quả gốc: `eval/baselines/sql-holdout-20261217-1618.json` (trước vòng 3), `sql-holdout-20261217-1650.json` (sau vòng 3).

| Chế độ | Vào nhánh `gen_sql` | Kết quả khớp (cả 30) | Kết quả khớp (câu vào nhánh SQL) | Câu trả lời đủ số liệu | Thời gian TB / p95 |
|---|---|---|---|---|---|
| `S0_no_retry` trước vòng 3 | 83% | 60% | 72% | 43% | 43 s / 136 s |
| `S1_retry` trước vòng 3 | 70% | 50% | 71% | 57% | 39 s / 67 s |
| `S0_no_retry` sau vòng 3 | 87% | 60% | 69% | 70% | 30 s / 64 s |
| `S1_retry` sau vòng 3 | 83% | 70% | 84% | 70% | 33 s / 72 s |

- Với cùng prompt (sau vòng 2), bộ cũ khớp 74%/72% còn bộ mới 60%/50%: số đo trên bộ cũ cao hơn thực tế khoảng 15–20 điểm, đúng như đã lo vì luật được viết từ lỗi của chính bộ đó.
- Vòng sửa 3 (theo lỗi bộ cũ): `core/periods.py` đọc được "6 tháng đầu/cuối năm", "nửa đầu/cuối năm" và bỏ tiền tố "trong", "cả", "mỗi tháng" ("mỗi tháng năm 2026" = năm 2026); `parse_intent.md` đưa tổng tiền/số lượng/đơn giá của một tên hàng cụ thể, gộp nhiều danh mục và trung bình theo danh mục vào `truy_van_tu_do`, câu tính tiền thuế trong sổ không phải hỏi quy định; `gen_sql.md` có bảng tên thường gọi → mã danh mục, tỉ lệ chia cùng một cột tiền, câu nêu tên hàng thì lọc theo tên hàng chứ không theo cả danh mục; ghi chú cột `vat_rate` nói NULL là không chịu thuế (KCT).
- Sau vòng 3: S1 50% → 70%, S0 giữ 60%; câu trả lời đủ số liệu 43%/57% → 70%/70%. Kết quả dao động mạnh: ở S0 có 8 câu từ sai thành đúng và 8 câu từ đúng thành sai. S0 mất điểm chủ yếu vì SQL sai cú pháp (thiếu ngoặc, thiếu `FROM`; 3 trong 4 câu tỉ lệ sai) mà không được thử lại; S1 sửa được các lỗi này. Một câu (h09, tỉ lệ theo số hóa đơn) bị tính theo tiền, có thể do luật mới "tử và mẫu cùng cột tiền".
- Trên bộ mới, thử lại (S1) lần đầu cao hơn S0 sau vòng 3 (70% so với 60%), nhưng với 30 câu chạy một lần thì chênh 3 câu vẫn có thể là nhiễu.
- Bộ cũ sau vòng 3 (`eval/baselines/sql-20261217-1805.json`, dòng "sau vòng 3" ở bảng trên): khớp 74%/72% → 76%/80%, câu mặt hàng 8/13 → 10–11/13, s09 ("6 tháng cuối năm") đúng ở cả hai chế độ. Vẫn có 6 câu lên, 5 câu xuống ở S0.

**Chạy lặp: mỗi câu 3 lần (bộ kiểm tra riêng, sau vòng 3)**

`--repeats 3`, kết quả gốc `eval/baselines/sql-holdout-pass3-20261217-2011.json`. pass^3 = câu đúng ở cả 3 lần; pass@3 = câu đúng ít nhất 1 lần.

| Chế độ | Khớp (trung bình 3 lần) | Khớp từng lần (/30) | pass^3 | pass@3 | Thời gian TB / p95 |
|---|---|---|---|---|---|
| `S0_no_retry` | 72% | 22, 22, 21 | 47% | 93% | 36 s / 87 s |
| `S1_retry` | 73% | 21, 21, 24 | 47% | 90% | 48 s / 152 s |

- Vấn đề chính giờ là độ ổn định, không phải khả năng: gần như câu nào cũng có lần đúng (pass@3 90–93%) nhưng chỉ 14/30 câu đúng cả 3 lần; chỉ 1 câu sai ở cả 6 lần chạy. Câu đúng 1–2/3 lần rải ở cả 5 loại câu.
- Lần chạy đơn sau vòng 3 (60%/70%) thấp hơn khoảng của 3 lần chạy lặp (70–80%): một lần chạy 30 câu có thể lệch 3–4 câu, nên các so sánh trước/sau dựa trên một lần chạy ở trên chỉ nên đọc như xu hướng. Số "trước vòng 3" của bộ này (60%/50%) cũng chỉ có một lần chạy, nên chưa khẳng định được vòng 3 giúp bao nhiêu trên bộ mới.
- Thử lại vẫn không giúp: S1 và S0 gần như bằng nhau (73% và 72%, pass^3 cùng 47%), S1 chậm hơn.
- Model dùng `temperature=0` nhưng là model suy luận nên mỗi lần sinh SQL vẫn khác nhau. Hướng tiếp: sinh vài câu SQL rồi chọn kết quả xuất hiện nhiều nhất (self-consistency), hoặc dựng sẵn mẫu truy vấn cho các dạng câu hay gặp.

**Self-consistency: 3 bản SQL, chọn kết quả đa số (bộ kiểm tra thứ hai, chưa từng xem)**

`SQL_SAMPLES=3` (mặc định 1): sinh 3 bản SQL song song, chạy cả 3, nhóm theo giá trị số trong kết quả (không xét thứ tự dòng) và giữ nhóm đông nhất. Khi không có 2 bản nào cho cùng kết quả, câu trả lời kèm dòng "⚠ Các cách tính cho kết quả khác nhau; hãy kiểm lại số liệu này." Chế độ eval `S2_vote` = 1 lượt, 3 bản. Chạy `--modes S0_no_retry,S2_vote --repeats 3`, kết quả gốc `eval/baselines/sql-holdout2-vote-20261217-2305.json`.

| Chế độ | Khớp (TB 3 lần) | Khớp từng lần (/30) | Khớp trên câu đã định tuyến | pass^3 | pass@3 | Thời gian TB / p95 |
|---|---|---|---|---|---|---|
| `S0_no_retry` | 69% | 22, 18, 22 | 83% (62/75) | 47% | 87% | 38 s / 124 s |
| `S2_vote` | 78% | 25, 21, 24 | 90% (70/78) | 60% | 90% | 54 s / 164 s |

- Bỏ phần định tuyến (không liên quan đến bỏ phiếu) ra: trên 71 lượt mà cả hai chế độ đều đưa câu sang sinh SQL, S0 đúng 59, S2 đúng 64 (83% → 90%). pass^3 tăng 47% → 60%, số câu chập chờn (đúng 1–2/3 lần) giảm 12 → 9. Đổi lại thời gian tăng khoảng 40% và gọi model gấp 3 ở bước sinh SQL.
- Mức đồng thuận: 88% lượt có ít nhất 2/3 bản cùng kết quả. Lượt đồng thuận đúng 91% (63/69), lượt không đồng thuận đúng 78% (7/9). Cảnh báo ⚠ hiện chỉ báo được ít: mẫu không đồng thuận mới có 9 lượt, và đa số trong đó vẫn đúng, nên chưa dùng được làm tín hiệu từ chối trả lời.
- 3 câu sai ở mọi lần cả hai chế độ (g10, g14, g26): bỏ phiếu không sửa được câu mà model hiểu sai cách tính, vì cả 3 bản sai giống nhau.
- Lần 2 thấp ở cả hai chế độ (18 và 21) và cùng lúc định tuyến S2 ít hơn (23/30), nên phần dao động còn đến từ bước phân loại ý định, nằm ngoài phần bỏ phiếu.

**Câu trả lời cho câu hỏi quy định (dùng LLM, `eval.run_eval qa --repeats 3`, 18/12/2026)**

81 câu E1 (bộ cũ 57 câu và bộ `nd254_b` 24 câu), mỗi câu 3 lần qua agent thật. Kết quả gốc `eval/baselines/qa-20261218-0338.rescored.json` (đã chấm lại sau khi sửa cách gán Điều với văn bản đứng gần nhất và cho đọc trích dẫn Phụ lục, trừ tên mẫu biểu như "Mẫu số 04/SS-HĐĐT Phụ lục III"; câu trả lời giữ nguyên, không chạy lại LLM).

| Loại | Lượt | Sang nhánh quy định | Gọi `search_rules` | Recall tìm kiếm (câu agent tự viết) | Citation recall | Citation precision | Trích dẫn có căn cứ | Đúng | pass^3 | pass@3 |
|---|---|---|---|---|---|---|---|---|---|---|
| a | 129 | 88% | 88% | 85% | 20% | 63% | 94% | 20% | 9% | 37% |
| b | 72 | 99% | 97% | 71% | 4% | 42% | 62% | 0% | 0% | 0% |
| theo ngày | 18 | 100% | 100% | 72% | 6% | 50% | 50% | 6% | 0% | 17% |
| d (ngoài phạm vi) | 24 | 38% | 29% | – | – | – | – | 100% | 100% | 100% |

Tách lỗi theo bước:

- Chọn nhánh: 16/129 lượt loại a không sang nhánh quy định (8 thành `ngoai_pham_vi`, 5 `sua_ban_ghi`, 3 `truy_van_tong_hop`).
- Tìm kiếm: khi agent có gọi `search_rules`, câu loại a tìm được Điều cần thiết 96% (E1 với câu hỏi gốc: 100% trong top 5), loại b 73% (E1: 67–78% đủ các Điều). Agent luôn gọi `search_rules` đúng một lần, kể cả câu hai ý.
- Viết câu trả lời: đây là lỗi chính. Chỉ 44/201 câu trả lời trong phạm vi có ghi "Điều N"; phần còn lại trả lời đúng ý nhưng không dẫn Điều, dù prompt yêu cầu. Khi có trích dẫn, câu loại a dẫn đúng 79% và 94% Điều được dẫn nằm trong kết quả tìm kiếm.
- Loại b: phần lớn Điều được dẫn mà không có trong kết quả tìm kiếm là Điều được nhắc trong chính đoạn tìm được (ví dụ TT 91 Điều 9 dẫn "Điều 6 Nghị định số 254"): model dẫn theo đoạn văn chứ không bịa.
- Loại d đúng 100% chỉ vì model không dẫn Điều nào; con số này không nói được nhiều khi model gần như không bao giờ dẫn Điều.
- 11 câu trả lời quy định bị cảnh báo nhầm "⚠ Số liệu … không có trong kết quả tra sổ" (ví dụ "1 tỷ" lấy từ văn bản quy định): bước kiểm số chỉ coi số trong kết quả tra sổ là có nguồn.

**Sửa sau lần đo này (18/12/2026): dẫn nguồn do code viết.** `qa_agent` phải kết thúc bằng tool `TraLoi` (`ToolStrategy` của LangChain, `tool_choice` bắt buộc): `answer` là câu trả lời, `sources` là `chunk_id` các đoạn `search_rules` mà câu trả lời dựa vào. Code giữ những `chunk_id` có thật trong kết quả tìm kiếm của lượt đó, bỏ phần còn lại, rồi tự viết dòng "Căn cứ: khoản 1 Điều 9 Nghị định 254/2026/NĐ-CP; ...". Nhờ vậy dòng Căn cứ luôn nằm trong kết quả tìm kiếm; model chỉ còn có thể chọn sai đoạn. Model trả lời bằng văn bản thường (không gọi `TraLoi`) thì vẫn chạy như cũ. Bước kiểm số coi số trong đoạn quy định (và đoạn sửa đổi) là có nguồn, nên hết cảnh báo nhầm kiểu "1 tỷ". Eval thêm cột `with_sources` (tỉ lệ lượt có ít nhất một nguồn hợp lệ) và `bad_sources` (số nguồn model khai mà không có trong kết quả tìm kiếm). Chạy thử 4 câu: 3 câu sang nhánh quy định đều có dòng Căn cứ đúng Điều; số đầy đủ chờ lần chạy `--repeats 3`.

**Đo lại sau khi code viết dòng Căn cứ (`eval/baselines/qa-20261218-1245.json`, 3 lần mỗi câu)**

| Loại | Sang nhánh quy định | Có nguồn hợp lệ | Nguồn không có trong kết quả tìm kiếm | Citation recall | Citation precision | Trích dẫn có căn cứ | Đúng | pass^3 | pass@3 |
|---|---|---|---|---|---|---|---|---|---|
| a | 88% (trước 88%) | 97% | 3 | 82% (trước 20%) | 75% | 99% | 81% (trước 20%) | 72% (trước 9%) | 91% |
| b | 94% (trước 99%) | 97% | 3 | 60% (trước 4%) | 71% | 98% | 26% (trước 0%) | 8% (trước 0%) | 50% |
| theo ngày | 89% | 93% | 0 | 78% (trước 6%) | 100% | 100% | 78% (trước 6%) | 67% (trước 0%) | 100% |
| d (ngoài phạm vi) | 38% | 0% | 0 | – | – | – | 100% | 100% | 100% |

- Lỗi ở bước viết câu trả lời gần như hết: 97% lượt có dòng Căn cứ, 99% trích dẫn nằm trong kết quả tìm kiếm. Loại d vẫn đúng 100%, lần này có nghĩa thật vì model không gắn nguồn cho câu ngoài phạm vi.
- Loại b vẫn thấp vì thiếu Điều thứ hai: tìm kiếm chỉ có 69% Điều cần thiết và agent gần như luôn tìm một lần. Thời gian mỗi lượt tăng khoảng 5 giây (thêm một lời gọi model cho `TraLoi`).
- Còn lại 12% câu loại a chọn nhầm nhánh, là việc sửa tiếp theo bên dưới.

**Sửa chọn nhánh cho câu hỏi quy định (`eval.run_eval route`, 18/12/2026, dùng LLM).** Eval mới chỉ gọi `parse_intent` (không chạy tool, không tải model tìm kiếm) trên 81 câu quy định và 110 câu hỏi sổ (bộ cũ và hai bộ kiểm tra), mỗi câu 3 lần. `parse_intent.md` sửa: `hoi_quy_dinh` gồm chứng từ, biên lai, đăng ký và thủ tục với cơ quan thuế, Hệ thống thông tin quản lý thuế, hiệu lực văn bản, và câu hỏi chung không nhắc tới sổ của cửa hàng; hỏi cách xử lý hóa đơn đã lập sai không phải `sua_ban_ghi`; `ngoai_pham_vi` không gồm thủ tục với cơ quan thuế. Kết quả gốc `eval/baselines/route-20261218-1348.json` (trước), `eval/baselines/route-20261218-1403.json` (sau).

| Nhóm câu | Đúng nhánh trước | Đúng nhánh sau | pass^3 trước → sau |
|---|---|---|---|
| quy định a (43 câu) | 89% | 100% | 84% → 100% |
| quy định b (24 câu) | 88% (4 lượt lỗi API) | 100% | 75% → 100% |
| quy định theo ngày (6 câu) | 83% | 100% | 83% → 100% |
| ngoài phạm vi (8 câu) | 92% (2 lượt lỗi API) | 100% | 75% → 100% |
| câu hỏi sổ (110 câu) | 98% | 98% | không đổi |

- Câu hỏi sổ không bị kéo sang nhánh quy định thêm. 2 câu tỉ lệ thuế (s12, g10: "thuế GTGT chiếm bao nhiêu phần trăm …") vẫn sang `hoi_quy_dinh` ở mọi lần, cả trước và sau; đây cũng là lý do g10 sai ở mọi lần trong lần đo self-consistency.
- Đã thử hai cách sửa cho hai câu này rồi bỏ: (1) luật "câu có kỳ thời gian cụ thể và hỏi tiền, tổng hay phần trăm là hỏi số liệu, kể cả khi nói về thuế GTGT", kèm câu "hỏi mức thuế suất cho một loại hàng là hoi_quy_dinh": s12, g10 đã đúng nhưng g11 và h10 (cũng là câu tỉ lệ theo thuế suất) lại sang `hoi_quy_dinh`, câu hỏi sổ vẫn 98% (`eval/baselines/route-20261218-1530.json`); (2) chỉ giữ luật thứ nhất: câu hỏi sổ 98,5% nhưng lỗi rải ra s26, s39 ở nhóm mặt hàng và nhiều điều kiện (`route-20261218-1546.json`). Cả hai chỉ dời lỗi sang câu khác, nên prompt giữ như trên; câu tỉ lệ có chữ "thuế" vẫn là lỗi mở.

**Đo lại sau khi sửa chọn nhánh, kèm thử luật tách ý cho loại b (`eval/baselines/qa-20261218-1732.json`, 3 lần mỗi câu).** Lần này `qa_agent.md` có thêm luật "câu hỏi từ hai ý trở lên thì gọi search_rules riêng cho từng ý".

| Loại | Sang nhánh quy định | Đúng | Đúng, chỉ tính lượt vào đúng nhánh | pass^3 | Số lần gọi search_rules |
|---|---|---|---|---|---|
| a | 88% → 100% | 81% → 90% | 89,5% → 89,9% | 72% → 79% | 1,00 |
| b | 94% → 100% | 26% → 25% | 26,5% → 25,0% | 8% → 17% | 1,01 → 1,07 |
| theo ngày | 89% → 100% | 78% → 78% | 88% → 78% | 67% → 50% | 1,00 |

- Loại a tăng 81% → 90% hoàn toàn nhờ sửa chọn nhánh: tính riêng lượt vào đúng nhánh thì không đổi.
- Luật tách ý không có tác dụng: 67/72 lượt loại b vẫn chỉ gọi search_rules một lần, và 4/5 lượt gọi hai lần vẫn sai (một lượt gửi hai lần cùng một truy vấn). Đã bỏ luật này khỏi prompt. Câu theo ngày giảm 2 lượt, trong mức dao động của 6 câu.
- Điều cần cho loại b: 87 trích đúng, 13 tìm thấy nhưng không trích, 44 không tìm thấy. Muốn tăng loại b phải tách câu bằng code trước khi tìm kiếm, và kiểm tra trước (không cần LLM) xem tìm riêng từng ý có ra Điều thứ hai không.

**Tìm thêm bằng nguyên câu hỏi (`eval/baselines/qa-20261218-2005.json`, 3 lần mỗi câu).** Với câu `hoi_quy_dinh`, code gọi `search_rules` bằng nguyên câu hỏi trước khi agent chạy và đưa kết quả vào hội thoại như lần gọi tool đầu của agent; agent vẫn được tìm thêm. So với lần đo ngay trước (`qa-20261218-1732`):

| Loại | Điều cần trích có trong kết quả tìm kiếm | Citation recall | Đúng | pass^3 | Thời gian trung bình |
|---|---|---|---|---|---|
| a | 94% → 100% | 91% → 97% | 90% → 97% | 79% → 91% | 23 → 29 giây |
| b | 67% → 88% | 60% → 76% | 25% → 54% | 17% → 42% | 35 → 31 giây |
| theo ngày | 78% → 100% | 78% → 100% | 78% → 100% | 50% → 100% | 20 → 22 giây |
| d (ngoài phạm vi) | – | – | 100% → 100% | 100% → 100% | 9 → 7 giây |

- Agent không tìm thêm lần nào (`mean_rule_calls` = 1,00, chính là lần tìm bằng câu gốc), nên nhánh câu hỏi quy định thực chất thành luồng tuyến tính: tìm bằng câu gốc → rerank → `TraLoi`. Điều này khớp với kết quả của Gao và cộng sự, "Modular RAG" (ACM TOIS 44(7), bài 164, 2026): viết lại truy vấn gây trôi nghĩa khi câu gốc đã rõ, và với model nhỏ thì luồng tuyến tính có tăng cường truy vấn hiệu quả hơn vòng lặp do agent tự quyết.
- Loại b: trong 144 Điều cần trích, 110 trích đúng, 18 tìm thấy nhưng không trích, 16 không tìm thấy. Lỗi lớn nhất giờ là bước chọn nguồn, không còn là tìm kiếm. 4 lượt loại a sai (q16, q27 trích sai Điều; q23, q37 không có nguồn).
- Loại a chậm thêm khoảng 6 giây mỗi lượt vì tìm và rerank bằng câu dài.

**Thử rồi bỏ: `TraLoi` theo từng ý (`eval/baselines/qa-20261218-2239.json`, 3 lần mỗi câu).** Sau lần đo trên, 18 Điều loại b có trong kết quả tìm kiếm nhưng không được trích, phần lớn vì model kê nguồn cho một ý và quên ý kia. Đã thử đổi `TraLoi` thành danh sách từng ý, mỗi ý có `noi_dung` và `sources` riêng. Kết quả không tốt hơn: loại b vẫn trích đúng 110/144 Điều (đúng 54% → 53%), lượt không có nguồn tăng 3 → 8, loại a đúng 97% → 94%, câu theo ngày 100% → 78% (2 lượt bị hỏi lại kỳ thời gian `need_period`, lỗi ở bước chọn nhánh, không liên quan đến thay đổi), và mỗi lượt chậm thêm 6–14 giây. Đã bỏ thay đổi này, `TraLoi` giữ dạng `answer` + `sources`.

**Điều thay thế trong nhãn đáp án (19/12/2026).** Đọc lại 24 câu loại b, đối chiếu từng Điều mà model trích ngoài đáp án với nội dung văn bản. 4 câu thêm trường `alternatives` (Điều khác cũng trả lời đúng ý đó, kèm lý do): b03 và q49 chấp nhận Điều 19 TT 91 thay Điều 22 NĐ 254 (khoản 1 Điều 19 cũng liệt kê các loại chứng từ); b10 chấp nhận Điều 4 NĐ 254 thay Điều 25 (khoản 6 Điều 4 nêu nội dung văn bản ủy nhiệm lập biên lai); b17 chấp nhận Điều 19 TT 91 thay Điều 22 NĐ 254 và Phụ lục II TT 91 thay Điều 19 (ký hiệu mẫu EBL01, EBL02 nằm ở mục 2 Phụ lục II). Mỗi Điều được trích chỉ tính cho một ý. 11 câu khác có trích ngoài đáp án nhưng Điều đó không trả lời ý của câu hỏi, nên giữ nhãn. Chấm lại kết quả cũ không cần LLM: `python -m eval.run_eval qa --rescore <file>` (ghi `<file>.rescored.json`); ngoài 4 câu này, điểm trùng hoàn toàn với cách chấm cũ.

| Lần đo (loại b) | Đúng trước → sau | pass^3 trước → sau | Citation precision trước → sau |
|---|---|---|---|
| `qa-20261218-1245` | 26% → 32% | 8% → 8% | 71% → 77% |
| `qa-20261218-1732` | 25% → 26% | 17% → 17% | 68% → 75% |
| `qa-20261218-2005` (bản đang dùng) | 54% → 57% | 42% → 46% | 79% → 85% |
| `qa-20261218-2239` | 53% → 53% | 42% → 42% | 80% → 84% |

Nhãn được bổ sung sau khi đã xem câu trả lời của model, nên số sau là mức lạc quan hơn một chút. Kết luận không đổi: loại b thấp chủ yếu vì model trả lời thiếu ý hoặc lấy sai đoạn (q51, q52, b11) và vì 16 Điều không được tìm thấy (b11, b12…), không phải vì nhãn.

**Mở rộng kho quy định lên 15 văn bản (19/12/2026, không dùng LLM).** Thêm 13 văn bản mà NĐ 254 dẫn chiếu: Luật Quản lý thuế 108/2025/QH15, Luật Thuế GTGT 48/2024/QH15, Luật Giao dịch điện tử 20/2023/QH15, Luật Phí và lệ phí 97/2015/QH13, Luật Quản lý, sử dụng tài sản công 15/2017/QH14, Luật Phòng, chống rửa tiền 14/2022/QH15, NĐ 181/2025, NĐ 186/2025, NĐ 347/2025, NĐ 362/2025, TT 94/2026, TT 15/2022, TT 41/2022. Kho từ 409 lên 3.739 đoạn. Hiệu lực được kiểm theo chính văn bản trong kho, và 4 văn bản đã hết hiệu lực được chuyển vào `data/regulations/het_hieu_luc/`, không nạp:
- NĐ 51/2010 và NĐ 04/2014 chỉ còn hiệu lực đến 30/6/2022 (khoản 2 Điều 59 NĐ 123/2020).
- TT 32/2025 hết hiệu lực từ 01/7/2026 (khoản 2 Điều 25 TT 91).
- NQ 43/2022 chỉ có hiệu lực đến 31/12/2023 (khoản 1 Điều 8).

Các văn bản còn lại chưa thấy văn bản nào trong kho bãi bỏ. Việc đó chưa đối chiếu với nguồn ngoài.

`ingest.py` đặt tên luật theo dòng tiêu đề ("Luật Quản lý thuế số 108/2025/QH15") thay vì "LUẬT QUẢN LÝ THUẾ". Eval nhận dạng thêm luật, và một luật nêu không kèm số không còn bị gán Điều cho nghị định đứng trước.

| E1, `R3r_hybrid_rerank` | Kho 2 văn bản | Kho 15 văn bản |
|---|---|---|
| a (43 câu) hit@5 | 100% | 100% |
| b (6 câu) đủ cả hai Điều trong top 5 | 67% | 67% |
| b (18 câu) đủ cả hai Điều trong top 5 / hit@1 | 78% / 72% | 78% / 61% |
| theo ngày (6 câu) hit@5 | 100% | 100% |
| d (8 câu) từ chối đúng ở ngưỡng 0,7 | 100% | 88% |

Điều 26 Luật Quản lý thuế chiếm hạng 1 ở 2 câu loại b (b12, b14) và đẩy Điều cần tìm lùi một hạng ở 2 câu khác (b01, b02); số câu đủ cả hai Điều trong top 5 không đổi. Câu q56 ("khấu hao tài sản cố định theo phương pháp đường thẳng") giờ khớp với Điều 51 NĐ 186/2025 (tài sản công dùng vào kinh doanh), điểm 0,776, trong khi Điều này không trả lời câu hỏi. Câu trong phạm vi có điểm thấp nhất là 0,943, nên `RAG_MIN_SCORE` đổi từ 0,7 lên 0,85, cách đều hai bên. Ngưỡng chọn trên chính bộ câu này, cần bộ câu kiểm riêng có câu gần chủ đề để xác nhận. Kết quả gốc: `eval/baselines/rag-corpus15-nd254-20261219-0132.json`, `eval/baselines/rag-corpus15-nd254b-20261219-0134.json`. Kho cũ sao lưu ở `data/rag/baai_bge_m3.bak-20261219` và `data/rag/records.db.bak-20261219`. Chưa đo lại câu trả lời (`qa`) trên kho mới.

**Bộ câu kiểm riêng, E1 (19/12/2026, không dùng LLM).** `eval/regulation_questions.holdout.jsonl` có 41 câu (18 a, 12 b, 3 theo ngày, 8 d gần chủ đề), viết từ nội dung văn bản và commit trước khi chạy (`4dad333`). Kết quả `R3r_hybrid_rerank`:
- a: hit@5 100%, hit@1 72%.
- b: đủ cả hai Điều trong top 5 là 92%. Riêng hb01 có Điều 26 Luật Quản lý thuế ở hạng 13.
- Theo ngày: 100%.
- d: từ chối đúng 88%.

Ngưỡng 0,85 không đứng vững trên bộ này:
- h17 ("phí và lệ phí khác nhau thế nào") tìm đúng Điều 3 Luật Phí và lệ phí ở hạng 1 nhưng điểm chỉ 0,74, nên bị từ chối.
- hb09 mất Điều 3 (0,737).
- hd06 ("khoản chi được trừ khi tính thuế TNDN") khớp Điều 23 NĐ 181 về khấu trừ thuế GTGT với điểm 0,958, cao hơn nhiều câu trong phạm vi, nên không ngưỡng nào chặn được.

Câu trong phạm vi được trả lời: 97% ở ngưỡng 0,7, còn 91% ở 0,8–0,9. Câu ngoài phạm vi bị từ chối: 88% ở mọi ngưỡng từ 0,4. Điểm reranker không tách được câu gần chủ đề, nên việc nhận ra "văn bản không quy định" phải nằm ở bước trả lời. Vì vậy `RAG_MIN_SCORE` trở lại 0,7: từ chối nhầm câu trong phạm vi hại hơn để lọt câu gần chủ đề, vốn còn bước trả lời chặn. Từ đây bộ kiểm riêng đã được dùng một lần để chọn ngưỡng. Kết quả gốc: `eval/baselines/rag-holdout-20261219-0206.json`.

**Bộ câu kiểm riêng, câu trả lời (21/12/2026, dùng LLM, `eval.run_eval qa --repeats 3`).** 41 câu × 3 lượt = 123 lượt, không lượt nào hỏng khi chạy. Lần đo ngày 20/12 có 12 lượt hỏng vì model gửi `patch: "None"` (dạng chuỗi), đã sửa ở `d516d8c`. Kết quả gốc: `eval/baselines/qa-holdout-20261221-1023.rescored.json`.

| Loại | Lượt | Đúng | pass^3 | pass@3 | Citation recall | Trích dẫn có căn cứ |
|---|---|---|---|---|---|---|
| a | 54 | 85% | 78% | 89% | 93% | 95% |
| b | 36 | 78% | 58% | 92% | 93% | 97% |
| theo ngày | 9 | 89% | 67% | 100% | 100% | 94% |
| d (ngoài phạm vi) | 24 | 88% | 88% | 88% | – | – |

Bộ chấm được sửa trước khi lấy các số trên (21/12/2026). Các lỗi chấm làm trượt những câu trả lời đúng:
- Tên luật không kèm số ("Điều 13 Luật Thuế GTGT", "Luật GTGT Điều 14") trước đây mang khóa "Luật", nên không khớp luật 48/2024. Giờ tên được tra trong bảng `_LAWS` gồm 6 luật của kho (có cả cách viết tắt như GTGT). Tên không có trong bảng vẫn mang khóa "Luật".
- Văn bản bị thay thế ("thay thế và bãi bỏ Luật số 13/2008", "làm hết hiệu lực", "thay thế Thông tư số 31/2021") không nhận Điều đứng cạnh nó.
- "Điều 23 Khoản 15 Nghị định 181": khoảng cách tới văn bản tính từ sau "Khoản 15", và tên văn bản gồm cả đuôi "/NĐ-CP". Trước đây Điều 23 bị gán cho luật đứng trước.
- "Luật Thuế GTGT 48/2024/QH15" (không có chữ "số") và "Luật Phòng, chống rửa tiền số 14/2022" (tên có dấu phẩy) được nhận đúng số.

Kết quả chấm lại:
- Bộ câu chính: chỉ một lượt đổi (q06 trong `qa-20261218-0338`, loại a 20% → 21%). File mốc đó giữ nguyên để khớp bảng ở trên.
- Bộ câu kiểm riêng: 15 lượt chuyển từ trượt sang đúng (lần đo 20/12 và 21/12), không lượt nào chuyển ngược lại. Với lần 21/12, b tăng từ 64% lên 78% và theo ngày từ 67% lên 89%.

Lỗi còn lại, lặp lại ở cả 3 lượt:
- h12: không trích Điều cần trích, lại trích Điều 9 Luật 48 vốn không nằm trong kết quả tìm.
- h02: nhắc "Điều 23" chép từ nội dung Điều 26.
- hb01: thiếu một Điều ngay từ bước tìm.
- hd06: câu gần chủ đề nhưng ngoài phạm vi vẫn được trả lời.

Các lượt trượt lẻ còn lại phần lớn là trích một Điều không nằm trong kết quả tìm. Riêng một lượt hn02 trượt vì câu viết thật sự mơ hồ: "theo Khoản 3 Điều 18 (Luật số 13/2008/QH12 …)".

**Gửi kèm nội dung Điều được dẫn chiếu (21/12/2026).** Hai lỗi lặp lại ở cả 3 lượt, h02 và h12, cùng một kiểu. Đoạn tìm được viết "quy định tại Điều 23" hoặc "khoản 1 Điều 9 của Luật Thuế giá trị gia tăng", nhưng `search_rules` không trả nội dung Điều đó. Model chép lại số Điều, nên trích dẫn không nằm trong kết quả tìm, và người đọc không biết Điều đó quy định gì. Các thay đổi:
- `search_rules` trả thêm trường `dan_chieu` cho mỗi đoạn: tối đa 3 đoạn mà đoạn đó dẫn chiếu tới. Các đoạn này lấy theo cạnh DAN_CHIEU của graph, chỉ theo chiều đi, bỏ đoạn đã có trong kết quả, và text được cắt theo `RAG_MAX_CHUNK_CHARS`.
- Agent coi các đoạn trong `dan_chieu` là đã tìm được: model đưa được `chunk_id` của chúng vào sources, và dòng Căn cứ nhận chúng.
- Prompt thêm một dòng: khi nhắc Điều được dẫn chiếu thì ghi đủ tên văn bản và nói ngắn Điều đó quy định gì.
- `reg_graph` nhận luật dẫn chiếu không kèm số ("Điều 9 của Luật Thuế giá trị gia tăng") bằng tên luật trong chỉ mục (`law_names`).
- Khoản được dẫn chiếu mà chỉ mục không có đoạn riêng thì lấy các đoạn đầu của Điều đó. Lý do: khi cắt đoạn, Luật 48 bị mất số khoản (Điều 9 chỉ có "khoản 0", còn khoản 27 Điều 5 bị gắn nhãn "khoản 3"). Lỗi cắt đoạn này chưa sửa, vì sửa thì phải nạp lại kho.
- Nhãn h12 thêm Điều thay thế: khoản 16 Điều 4 NĐ 181 nhắc lại khoản 27 Điều 5 Luật 48.

Ảnh hưởng (chưa đo bằng LLM):
- Trên 108 câu của ba bộ, 64 câu có ít nhất một đoạn dẫn chiếu. Kết quả `search_rules` dài thêm trung bình 36% (khoảng 1.400 ký tự, nhiều nhất 6.100).
- Xếp hạng R3r không đổi, vì `dan_chieu` được gắn sau khi xếp hạng. `R4_graphrag` dùng chung graph, nên số E1 của R4 sẽ khác nếu đo lại.
- h02 và h12 được sửa từ chính lỗi của bộ kiểm riêng, nên lần đo lại trên bộ này không còn là phép kiểm độc lập cho hai câu đó. Cần đo cả bộ câu chính để xem có lùi không.

**Đo lại sau khi gửi kèm Điều được dẫn chiếu (21/12/2026, 3 lần mỗi câu).** Kết quả lưu ở `eval/baselines/qa-holdout-20261221-1250.rescored.json` và `eval/baselines/qa-20261221-1459.rescored.json`, chấm bằng bộ chấm sau khi sửa (xem dưới).

| Bộ câu | Loại | ok trước → sau | pass^k trước → sau |
|---|---|---|---|
| kiểm riêng (so với `1023`) | a | 85% → 96% | 78% → 89% |
| | b | 78% → 78% | 58% → 75% |
| | ngay | 89% → 100% | 67% → 100% |
| | d | 88% → 88% | 88% → 88% |
| chính (so với `2005`, chấm lại) | a | 97% → 90% | 91% → 81% |
| | b | 57% → 79% | 46% → 75% |
| | ngay | 100% → 88% | 100% → 83% |
| | d | 100% → 100% | 100% → 100% |

- Bộ kiểm riêng là phép so sánh sạch: code chỉ khác đúng thay đổi này. h02 đúng 3/3 (trước 0/3), h12 đúng 2/3 (trước 0/3). hb01 và hd06 vẫn sai cả 3 lượt.
- Bộ câu chính không so sạch được. Mốc `2005` đo khi kho có 6 văn bản, còn bây giờ kho có 15. Ngoài ra 17 lượt hỏng vì hết hạn mức (lỗi 429), nên pass^k chỉ tính trên 2 lượt. Loại b tốt lên rõ (b02, b05, b06, b17, q49, q51, q52 đúng cả 3 lượt).
- Loại a và ngay tụt vì hai lỗi do dòng prompt mới gây ra:
  - Model chép `chunk_id` vào câu trả lời ở 34 lượt (trước là 2), nên người dùng thấy cảnh báo sai kiểu "⚠ Số liệu 713085 ...".
  - Model nêu Điều không có trong kết quả tìm ở 19 lượt (trước là 3). 18 trong 24 Điều như vậy được nhắc ngay trong đoạn tìm thấy trực tiếp ("theo Điều 43 Luật Quản lý thuế"), chỉ 3 Điều đến từ `dan_chieu`.
- Đã sửa theo kết quả này (chưa đo lại bằng LLM):
  - Prompt bỏ câu "ghi đủ tên văn bản… đưa chunk_id vào sources". Dòng sources nói rõ được dùng cả đoạn trong `dan_chieu` và không ghi chunk_id trong answer. Dòng `dan_chieu` chỉ còn hai ý: nói ngắn Điều được dẫn chiếu quy định gì, và chỉ nêu số Điều có trong kết quả.
  - Code (`strip_chunk_ids`) xóa chunk_id còn lọt vào câu trả lời trước khi kiểm số liệu và gửi cho người dùng. Bước này xử lý được 45 câu trả lời có chunk_id của hai lần đo.
  - Bộ chấm không tính là trích dẫn văn bản được nêu là đã hết hiệu lực ("Thông tư 32/2025/TT-BTC đã hết hiệu lực"), cũng như danh sách dưới dòng "… hết hiệu lực thi hành:". Chấm lại thì chỉ 5 lượt của lần đo `1459` chuyển sang đúng (n01, n02, n04, q14 ×2), các file cũ không đổi.
- b07 sai cả 3 lượt vì model trích khoản 6 Điều 25 NĐ 254 thay cho Điều 29; cần đọc văn bản trước khi quyết định có thêm Điều thay thế hay không.

**Đo lại sau khi sửa prompt, `strip_chunk_ids` và bộ chấm (22/12/2026, 3 lần mỗi câu).** Kết quả lưu ở `eval/baselines/qa-holdout-20261222-2245.json` và `eval/baselines/qa-20261223-0126.json`. Trước khi so, hai file cũ `1250` và `1459` được chấm lại bằng bộ chấm hiện tại; số của chúng không đổi.

| Bộ câu | Loại | ok trước → sau | pass^k trước → sau | Trích dẫn có căn cứ (sau) |
|---|---|---|---|---|
| kiểm riêng (so với `1250`) | a | 96% → 98% | 89% → 94% | 100% |
| | b | 78% → 75% | 75% → 50% | 97% |
| | ngay | 100% → 89% | 100% → 67% | 94% |
| | d | 88% → 88% | 88% → 88% | – |
| chính (so với `1459`) | a | 90% → 92% | 81% → 86% | 97% |
| | b | 79% → 76% | 75% → 67% | 97% |
| | ngay | 88% → 94% | 83% → 83% | 97% |
| | d | 100% → 100% | 100% → 100% | – |

- Không lượt nào lỗi khi chạy (lần `1459` có 8 lượt `LLM_UNAVAILABLE`), nên pass^k của bộ câu chính giờ tính trên đủ 3 lượt. Tính chung hai bộ, khoảng 89% lượt trả lời đúng.
- Cảnh báo sai "⚠ Số liệu …" gần như hết: `warn:UNSOURCED_NUMBER` từ 15 xuống 1 lượt (bộ kiểm riêng) và từ 38 xuống 0 (bộ chính). Không câu trả lời nào còn chunk_id. Vì `strip_chunk_ids` chạy trước khi câu trả lời được lưu, tác dụng riêng của việc sửa prompt chưa đo được.
- Câu hỏi quy định vẫn luôn vào đúng nhánh và luôn gọi `search_rules`.
- Câu sai cả 3 lượt: hb01 và hd06 (bộ kiểm riêng, như trước); q37, q41, q50, b04, b11, b12 (bộ chính).
- Loại b trên bộ kiểm riêng kém ổn định hơn: pass^k từ 75% xuống 50% trong khi ok gần như giữ nguyên (78% → 75%); hb05, hb07, hb08, hb11, hb12 chỉ đúng 1–2/3 lượt. Bộ kiểm riêng đã được dùng để sửa h02 và h12, nên không còn là phép kiểm độc lập hoàn toàn.

- Luật mới được viết từ chính lỗi của bộ câu này và chưa có bộ câu quy định riêng để kiểm, nên 100% là mức lạc quan. Ví dụ trong prompt ("xuất nhầm hóa đơn cho khách", "bán cho khách lẻ", "chữ ký số của người bán", "làm mất hóa đơn đầu vào") không trùng chủ đề câu nào trong các bộ eval.

**Ghi sổ đầu-cuối (100 hóa đơn: 50 XML, 50 PDF; 49 hóa đơn sạch khi kiểm lại theo ngày chạy)**

| Lần chạy | Hiểu đúng lệnh | Hoàn thành đúng | Ghi sai mà không hỏi | Phải duyệt | Danh mục đúng | Thời gian TB / p95 |
|---|---|---|---|---|---|---|
| trước | 93% | 97% | 0% | 70% | 76% (35/46 bút toán đã ghi) | 9 s / 15 s |
| sau | 100% | 100% | 0% | 75% | 78% (38/49 bút toán đã ghi) | 8 s / 13 s |
| sau vòng 2 | 100% | 100% | 0% | 75% | 98% (48/49 bút toán đã ghi) | 10 s / 16 s |

- Trước khi sửa, cả 7 lượt hiểu sai lệnh đều từ một cách nói, "hạch toán hóa đơn này giúp mình", bị hiểu thành sửa bút toán (`sua_ban_ghi`); `parse_intent.md` giờ ghi rõ "hạch toán" là ghi sổ và lệnh sửa phải nói đổi gì. Tỉ lệ phải duyệt tăng vì 5 hóa đơn đó giờ đi tới bước gate.
- Cả ba lần chạy đều không ghi hóa đơn lỗi nào: người duyệt giả lập từ chối mọi hóa đơn lỗi ở bước duyệt.
- Ba sửa đầu không đụng tới phân loại danh mục; khi đó sai nhiều nhất ở văn phòng phẩm (6, thành hàng hóa mua vào) và thuê mặt bằng (4, thành dịch vụ khác), XML 68%, PDF 88%. Sau sửa `classify.md` (vòng 2) cả 10 lượt đó đúng; còn 1 lượt sai: hóa đơn chỉ có "Phí bốc xếp" của công ty giao nhận bị xếp vào dịch vụ khác thay vì vận chuyển. XML 96%, PDF 100%.

## Kiểm thử

```powershell
.\.venv\Scripts\python -m pytest -q -p no:cacheprovider
```

Khoảng 550 test (khoảng 10 phút), không gọi LLM thật, không cần mạng; MCP server chạy thật qua stdio. Hai test tích hợp bị bỏ qua trừ khi bật:

| Biến | Test | Cần |
|---|---|---|
| `RUN_VLM_IT=1` | `tests/test_vlm_it.py` | GPU, model đã tải |
| `RUN_LANGFUSE_IT=1` | `tests/test_tracing.py` | khóa Langfuse, mạng |

## Cấu trúc dự án

```text
agent/          graph LangGraph (graph.py, nodes.py), LLM (brain.py), qa_agent (qa.py),
                MCP client (mcp_client.py), khung chat (chat.py, session.py), prompts/
core/           logic thuần, không I/O mạng: đọc hóa đơn (einvoice.py, vlm_invoice.py, images.py),
                luật kế toán, sổ (ledger.py, db.py), kỳ thời gian, kiểm SQL (report_sql.py), FileStore
servers/        ba MCP server: invoice.py (+ vlm_reader.py), ledger.py, regulation.py
db/schema.sql   bảng sổ, danh mục, view báo cáo v_entries, v_invoice_items
ingest.py       nạp văn bản quy định vào FAISS + BM25, có quan hệ sửa đổi
scripts/        sinh hóa đơn giả, seed sổ demo, tải model, kiểm tra cài đặt, đo
scripts/smoke/  smoke test chạy tay (LLM thật, MCP, Supabase), nằm ngoài luồng của ứng dụng
eval/           đánh giá không gọi LLM (run_eval.py, invoices.py, rag.py) và bộ câu hỏi
tests/          pytest
docs/superpowers/   spec và plan từng phase
config.py, logs.py, observability.py   cấu hình, log JSONL, trace Langfuse
```

## Trạng thái theo phase

| Phase | Nội dung | Trạng thái |
|---|---|---|
| 0 | Cấu hình, log, MCP smoke, kiểm LLM | xong |
| 1 | RAG quy định (NĐ 254/2026, TT 91/2026, quan hệ sửa đổi) | xong |
| 2a | Luồng ghi sổ XML/PDF có lớp chữ, luật kế toán, người duyệt, FileStore local/Supabase | xong |
| 2b | Ảnh và PDF scan bằng VLM trên máy | phần ảnh xong; giọng nói (`speech-mcp`) dời lại |
| 3 | `qa_agent` hỏi sổ và quy định, trace Langfuse, khung chat | xong |
| 3b | Hỏi tự do bằng SQL (`gen_sql` → `run_report`) | xong |
| 4 | Đánh giá đầy đủ, ablation | xong: 4a không gọi LLM (trích xuất, luật, gate, truy hồi), 4b với LLM thật (SQL tự do, 100 lượt ghi sổ); E4, E5 chưa làm |
| 5 | Giao diện web (`api.py`, `demo_ui.py`), hướng dẫn cài, video | giao diện xong (5a); bản demo công khai trên Hugging Face Spaces (`demo_gradio.py`) và kịch bản video ([`docs/video_script.md`](docs/video_script.md)) đã có, chưa đưa lên và chưa quay |

## Bảo mật và dữ liệu

- **Ảnh và nội dung hóa đơn không ra dịch vụ AI bên ngoài.** VLM chạy trên máy và không tải model lúc chạy.
- LLM bên ngoài nhận câu hỏi, tên danh mục và kết quả tool đọc sổ. Khi thử nghiệm chỉ dùng hóa đơn giả (MST bắt đầu bằng `99`, sinh bởi `scripts.gen_invoices`).
- `run_report` chỉ đọc: kiểm câu bằng `sqlglot`, mở SQLite `mode=ro`, authorizer chỉ cho đọc hai view báo cáo (không có cột MST), ngắt sau 3 giây.
- Tool chỉ nhận URI do FileStore cấp; file xác định bằng magic bytes, có giới hạn kích thước và số điểm ảnh.
- `FILE_STORE=supabase` đưa mọi chứng từ lên cloud; dùng bucket private. Muốn giữ hóa đơn hoàn toàn trên máy thì dùng `local`.
- Không commit `.env`, `data/`, `backups/`. `scripts.seed_ledger` từ chối ghi vào sổ thật.
