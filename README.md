# SMB Accounting Assistant

**English** · [Tiếng Việt](README.vi.md)

### Record invoices and query the ledger in Vietnamese, through a LangGraph agent and MCP servers

**An agent that helps small-shop owners in Vietnam record VAT invoices (XML, PDF, photos) in a ledger, ask questions about the ledger, and look up invoice and tax regulations, all in plain Vietnamese.**

The agent does not post an entry it is unsure about: invoices that break an accounting rule are rejected; invoices with a low-confidence field, above the amount limit, or read from a photo stop and wait for a human (`/approve`, `/edit`, `/reject`). Numbers in answers come from the ledger through tools, never from the LLM. Invoice photos are read only by a model running on the local machine.

```mermaid
flowchart LR
    U[User<br/>agent.chat] --> A[LangGraph agent<br/>parse_intent → extract → validate → gate → post<br/>qa_agent · gen_sql]
    A -->|stdio MCP| I[invoice-mcp<br/>extract_invoice, validate_invoice<br/>local VLM Qwen2-VL-2B]
    A -->|stdio MCP| L[ledger-mcp<br/>add_entry, query_summary, run_report, …]
    A -->|stdio MCP| R[regulation-mcp<br/>search_rules: BM25 + vector + reranker]
    I --> F[(FileStore<br/>local or Supabase)]
    L --> DB[(SQLite<br/>data/ledger.db)]
    R --> V[(FAISS<br/>data/rag)]
    A -.trace.-> LF[Langfuse]
```

Scope and design source: the project proposal [`Proposal Trợ lý kế toán SMB bằng giọng nói + ảnh hóa đơn.md`](Proposal%20Trợ%20lý%20kế%20toán%20SMB%20bằng%20giọng%20nói%20+%20ảnh%20hóa%20đơn.md) (Vietnamese) and the per-phase specs in [`docs/superpowers/specs/`](docs/superpowers/specs/).

## At a glance

**Demo video:** _(link to be added after recording; script in [`docs/video_script.md`](docs/video_script.md))_

**The problem.** Owners of small shops in Vietnam receive VAT invoices as XML, PDF or phone photos, and must keep a ledger that follows Decree 254/2026 and the tax laws. They rarely have an accountant at hand, and a wrong entry or a wrong legal answer costs money.

**What I built.**
- **Agent with human review** (LangGraph): reads an invoice, checks 9 accounting rules, picks a category, and writes to the ledger only when it is safe; otherwise it stops and waits for `/approve`, `/edit` or `/reject` (`interrupt` with a SQLite checkpointer, so a pending turn survives a restart).
- **Three MCP servers** (stdio): `invoice-mcp` (XML/PDF parsers and a local VLM, Qwen2-VL-2B, for photos, so invoice images never leave the machine), `ledger-mcp` (SQLite ledger tools), `regulation-mcp` (legal search).
- **Legal RAG over 15 documents**: BM25 + bge-m3 vectors, RRF fusion, bge-reranker; amendment links between decrees; a reference graph that sends along the articles a passage refers to ("quy định tại Điều 23"); citations ("Căn cứ: …") written by code from the passages actually retrieved, not by the LLM.
- **Questions in plain Vietnamese**: a ReAct agent over read-only ledger tools, plus text-to-SQL for free-form questions with a `sqlglot` check, a read-only SQLite connection, an authorizer on two report views, and self-consistency voting over 3 SQL drafts.
- **Web page and API**: FastAPI backend and a Streamlit page with chat, upload, review cards and a ledger view. Langfuse tracing, structured JSON logs, 651 automated tests.

**Results** (details and every run in [Evaluation](#evaluation); the LLM is a free model behind a gateway, so LLM numbers are means of 3 runs):

| What is measured | Result |
|---|---|
| Invoice extraction, 200 synthetic invoices | 8/8 fields right on 200/200 XML and 200/200 PDF; the 9 rules have precision and recall 1.0 |
| Posting end to end, 100 invoices through the real agent | 100% task success, 0 invoices written wrong without review, category right 98% |
| Legal retrieval (reranked hybrid), 43 single-article questions | right article first 95%, in the top 5 100%; 8/8 out-of-scope questions refused |
| Legal answers, held-out set of 41 questions × 3 runs | answer cites the right article and nothing unretrieved: 98% single-article, 75% cross-document, 89% date questions; 88% of out-of-scope questions refused |
| Free-form ledger questions, unseen set of 30 × 3 runs | result matches 78% with 3-draft voting (69% without); right in all 3 runs 60% (47%) |
| Intent routing, 191 questions × 3 runs | regulation questions 100%, ledger questions 98% |

**How I worked.** Every change was measured before it was kept: no-LLM evals for each component, LLM evals with `--repeats 3` and pass^k, held-out question sets written before the fix they test, and changes that did not help were dropped and recorded (for example per-part answers, and a routing rule that moved other questions). Each design change is logged with its reason in Appendix B of the proposal.

**Limits, stated plainly.** The invoices are synthetic and made by the same project as the readers, so extraction numbers are an upper bound. Cross-document legal questions are the weakest type. Speech input is postponed. The web page has no login and is meant to run locally (see [Web page](#web-page)).

## Contents

- [Quick start](#quick-start)
- [Installation](#installation)
- [Configuration](#configuration)
- [Web page](#web-page)
- [Working session](#working-session)
- [MCP server tools](#mcp-server-tools)
- [Invoice flow](#invoice-flow)
- [Troubleshooting](#troubleshooting)
- [Logging and tracing](#logging-and-tracing)
- [Evaluation](#evaluation)
- [Testing](#testing)
- [Project structure](#project-structure)
- [Status by phase](#status-by-phase)
- [Security and data](#security-and-data)

## Quick start

Windows PowerShell, Python 3.11. Run from the repository root.

```powershell
# 1. Install once
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env        # then fill in OPENAI_BASE_URL, OPENAI_API_KEY, OPENAI_MODEL

# 2. Download the local models (once) and index the regulation documents for RAG
.\.venv\Scripts\python -m scripts.download_models
.\.venv\Scripts\python ingest.py data/regulations/254_2026_ND-CP_713085.docx
.\.venv\Scripts\python ingest.py data/regulations/91_2026_TT-BTC_699151.docx

# 3. Generate fake invoices and a demo ledger, then open the chat on the demo ledger
.\.venv\Scripts\python -m scripts.gen_invoices --n 200 --seed 0
.\.venv\Scripts\python -m scripts.seed_ledger
.\.venv\Scripts\python -m agent.chat --demo
```

Try in the chat (the agent speaks Vietnamese):

```text
> /file data/synth_invoices/xml/INV-0003.xml ghi sổ hóa đơn này          # record this invoice
> /approve
> Tháng này chi bao nhiêu cho văn phòng phẩm?                              # office supplies spend this month?
> Chi quý này so với quý trước tăng bao nhiêu phần trăm?                   # this quarter vs last, in %?
> Hóa đơn điện tử phải lập khi nào?                                        # when must an e-invoice be issued?
> /thoat                                                                   # quit
```

Prefer a browser page? See [Web page](#web-page).

The first start opens the three MCP servers (about 30 s; `invoice-mcp` preloads the image-reading libraries). The first invoice photo takes about 15 s more to load the model.

## Installation

Python 3.11, one virtualenv `.venv`. Every version is pinned with `==` in [`requirements.txt`](requirements.txt).

| Part | Main libraries | Needed for |
|---|---|---|
| Agent | `langgraph`, `langchain`, `langchain-mcp-adapters`, `langgraph-checkpoint-sqlite` | posting graph, `qa_agent`, saved review state |
| MCP servers | `mcp` (FastMCP) | the three stdio servers |
| Invoices | `defusedxml`, `pypdf`, `pdfplumber`, `pypdfium2`, `pillow` | XML, text-layer PDF, scanned PDF rendering, photos |
| Photo reading | `torch` (CUDA), `transformers`, `accelerate` | local VLM Qwen2-VL-2B |
| RAG | `faiss-cpu`, `rank-bm25`, `sentence-transformers` | `search_rules`: BM25 + bge-m3 + bge-reranker-v2-m3 |
| Free-form questions | `sqlglot` | checks LLM-written SQL before it runs |
| File storage | `supabase` | only with `FILE_STORE=supabase` |
| Tracing | `langfuse` | optional |

**GPU.** Reading photos needs a CUDA GPU with about 5 GB of VRAM (measured on an RTX 4050 Laptop 6 GB: 4.8 GB, about 16 s per photo). Without a GPU, XML and text-layer PDFs work as usual; photos return `VLM_UNAVAILABLE`.

**Local models.** `scripts.download_models` downloads `VLM_MODEL` into the HuggingFace cache. At run time `invoice-mcp` reads only that copy (`local_files_only`) and downloads nothing.

## Configuration

`config.py` is the only place that reads `.env`. The full template is [`.env.example`](.env.example). The agent passes each stdio server only the variables that server needs.

| Variable | Default | Meaning |
|---|---|---|
| `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL` | (empty) | **required**: an OpenAI-compatible LLM, used for intent, category, `qa_agent`, `gen_sql` |
| `VLM_MODEL`, `VLM_DEVICE` | `Qwen/Qwen2-VL-2B-Instruct`, `cuda` | local model that reads invoice photos |
| `RAG_DEVICE` | (empty: library chooses) | set `cpu` if photos return `VLM_UNAVAILABLE` because VRAM is full |
| `FILE_STORE` | `local` | `local` (`FILES_DIR`) or `supabase` (every document, XML, PDF and photo, is stored in the cloud) |
| `FILES_DIR` | `data/files` | document folder for `FILE_STORE=local`; file name is the sha256 |
| `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_BUCKET` | `invoices` | only with `FILE_STORE=supabase`; the bucket must be private |
| `DATABASE_PATH`, `CHECKPOINT_PATH` | `data/ledger.db`, `data/checkpoints.db` | ledger and graph state (`--demo` uses `data/ledger_demo.db`) |
| `VECTOR_STORE_DIR`, `EMBED_MODEL`, `RERANK_MODEL` | `data/rag`, `BAAI/bge-m3`, `BAAI/bge-reranker-v2-m3` | RAG index and models |
| `RAG_MIN_SCORE`, `RAG_MAX_CHUNK_CHARS` | `0.7`, `1500` | reranker score threshold, chunk size at ingest |
| `CONF_MIN`, `AUTO_LIMIT_VND` | `0.85`, `5000000` | below the confidence threshold or above the limit, wait for review |
| `MAX_FILE_MB`, `PDF_MAX_PAGES` | `10`, `5` | upload limits |
| `SHOP_TAX_ID` | (empty) | the shop's tax ID, for the `BUYER_INFO` rule |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` | (empty: tracing off) | Langfuse tracing |
| `LOG_DIR` | `logs` | JSONL logs of the agent and each server |

## Web page

A browser page for the same agent: chat, invoice upload, review card with buttons, and a ledger tab. It needs the setup from [Quick start](#quick-start) steps 1–2 (`.env` with the LLM, models, indexed regulations); for the demo ledger also step 3 (`gen_invoices`, `seed_ledger`).

**1. Start the backend** (terminal 1, keep it open):

```powershell
.\.venv\Scripts\python api.py --demo     # demo ledger data/ledger_demo.db
.\.venv\Scripts\python api.py            # or the real ledger data/ledger.db
```

Wait until it prints `Uvicorn running on http://127.0.0.1:8000` (about 30–60 s: it starts the three MCP servers and loads the regulation models). Check: open http://127.0.0.1:8000/health → `{"ok":true,...}`.

**2. Start the page** (terminal 2):

```powershell
.\.venv\Scripts\streamlit run demo_ui.py
```

Open http://127.0.0.1:8501. The title shows `· sổ demo` when the backend runs on the demo ledger.

**3. Use it**

| To | Do |
|---|---|
| Ask about the ledger or regulations | Type in the box at the bottom, press Enter: `Tháng này chi bao nhiêu theo danh mục?`, `Hóa đơn điện tử phải lập khi nào?` |
| Record an invoice | Tab **Chat** → **Upload** a `.xml`, `.pdf`, `.jpg` or `.png` (≤ 10 MB, e.g. `data/synth_invoices/xml/INV-0003.xml`) → button **Gửi <file>** (sends "ghi hóa đơn này"), or type your own instruction and press Enter |
| Review a paused invoice | A yellow box lists why it needs review (`TOTAL_MATCH`, `over_limit`, `source:image`...). Fix fields in the form (amounts as `33.000.000`), pick a category, then **Lưu bản sửa** (save edit, checks again), **Duyệt** (approve and write) or **Từ chối** (reject). **Bỏ lượt** drops the paused turn |
| Answer a follow-up question | When the agent asks back (e.g. which entry), type the answer in the box |
| See the ledger | Tab **Sổ**: 50 latest entries, newest first; **Làm mới** reloads |

Under each reply: the tools the agent called, the time, and a Langfuse trace link when tracing is on. Chat history lives in the browser tab only (lost on reload); entries stay in the ledger.

**Stop:** Ctrl+C in both terminals.

Both servers listen on `127.0.0.1` only (`.streamlit/config.toml`, `api.py`), and the API refuses POSTs sent straight from a browser page: the page has no login, so do not expose it to a network. Another API address: set `API_URL` before `streamlit run`.

| Page shows | Fix |
|---|---|
| `Chưa kết nối được api.py ở ...` | Backend not running or still loading: start step 1, wait for `Uvicorn running`, reload |
| `LLM đã hết lượt gọi (429)` | LLM quota reached: wait, or change `OPENAI_*` in `.env` and restart `api.py` |
| `Server MCP đã dừng` | An MCP server crashed: restart `api.py` |
| `LLM trả lời không đúng dạng` | The model replied twice without the required structure (often near the quota limit): send again in a few minutes; if it repeats, check the quota or `OPENAI_MODEL` |
| `Lượt này không còn chờ gì` | That review was already answered (double click); send a new turn |
| `[Errno 10048]` when starting `api.py` | Port 8000 in use: another `api.py` is still running |

### Run with Docker (one command)

Runs `api.py` and the Streamlit page in one container, on the demo ledger. Needs Docker Desktop running, an LLM in `.env`, and steps 1–3 of [Quick start](#quick-start) done (RAG index in `data/rag`, fake invoices in `data/synth_invoices`, models in `%USERPROFILE%\.cache\huggingface`). The image holds the code, the RAG index and the fake invoices (the only two folders of `data/` that `.dockerignore` lets in); `.env` and the models are not in it. The demo ledger is made inside the container at start, so `docker compose down` then `up` gives a fresh demo ledger, and the real `data/ledger.db` is never touched. After rebuilding `data/rag`, run with `--build` so the image gets the new index.

```powershell
docker compose up --build                      # http://localhost:8501, this machine only
docker compose --profile public up --build     # plus a public link https://....trycloudflare.com
```

- The first build takes 10–20 minutes (CUDA torch); later runs reuse it. Start-up takes about a minute: the page waits for `api.py` to answer.
- Public link: in the log, the line with `trycloudflare.com` (`docker compose logs tunnel`). It is a Cloudflare quick tunnel: no account, a new link each run, no uptime promise from Cloudflare. The tunnel runs in a container, so Windows Defender does not block it the way it blocks Gradio's `frpc`.
- The Streamlit page has no login: anyone with the public link can use it. The container always uses the demo ledger and caps questions at 150 a day (`DEMO_MAX_TURNS_PER_DAY` in `docker-compose.yml`). `api.py` listens only on `127.0.0.1` inside the container, never outside.
- An `OPENAI_BASE_URL` on `localhost` (a gateway on this machine) becomes `host.docker.internal` inside the container; that gateway must be running.
- `gpus: all` lets the VLM read photos; on a machine without an NVIDIA GPU delete that line (photos then give `VLM_UNAVAILABLE`). Retrieval models run on CPU (`RAG_DEVICE=cpu`) so a 6 GB GPU fits the VLM (4.7 GB). The first photo after each start waits about 80 s more while the VLM loads from the mounted model folder; later photos take 12–18 s.
- Stop: Ctrl+C, or `docker compose down`.

### Deploy on Azure (Container Apps + Azure OpenAI)

A fixed HTTPS link that does not depend on this machine. The agent already talks to any OpenAI-compatible endpoint, so Azure OpenAI needs no code change, only `.env`:

```
OPENAI_BASE_URL=https://<resource>.openai.azure.com/openai/v1/
OPENAI_API_KEY=<key from the Azure portal>
OPENAI_MODEL=<deployment name>
```

`Dockerfile.azure` builds a self-contained image for Container Apps, which has no GPU and no host folders: CPU torch, `bge-m3` and `bge-reranker-v2-m3` baked in (`HF_HUB_OFFLINE=1`), photo upload off (`ACCEPT_IMAGES=0`). XML and PDF invoices, ledger questions and regulation questions work as in the Docker run. With Azure CLI (`az login`) and Docker Desktop:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\azure\deploy.ps1                 # build here, push to ACR, create or update the app
powershell -ExecutionPolicy Bypass -File deploy\azure\deploy.ps1 -CloudBuild     # build in Azure instead (az acr build)
```

- The script creates a resource group, an Azure Container Registry (Basic), a Container Apps environment and the app (4 vCPU, 8 GiB, port 8501, external HTTPS), then prints the link. Run it again after a code change.
- The API key goes in as a Container Apps secret (`secretref:openai-key`), not as a plain environment variable. A `localhost` base URL is refused: Azure cannot reach a gateway on this machine.
- Replicas: at most 1, because the ledger and chat state are SQLite files inside the container (they reset when it restarts). At least 0, so the app scales to zero when idle and costs nothing then; the first visit after that waits 2–3 minutes while the models load.
- The page has no login; questions are capped at 150 a day (`DEMO_MAX_TURNS_PER_DAY`), as in the Docker run.
- Checked locally with the same image, no GPU and no mounted folders: page up in about 60 s, no call to the Hugging Face hub, a regulation question answered with its citation (65 s for the first, models loading), an XML invoice sent to review. Memory stayed under 2 GiB; with 2 CPUs a regulation question took 150 s, hence 4 vCPU. Not yet run on Azure itself.

### Public demo (Hugging Face Spaces)

To send a link people can try without installing anything. The page is Gradio (`demo_gradio.py`, same features as `demo_ui.py`) because Hugging Face lets free accounts run Gradio Spaces only on **ZeroGPU** hardware; Docker Spaces and Gradio on CPU need PRO. On the Space, `demo_gradio.py` refreshes the demo ledger, downloads bge-m3 and bge-reranker, and runs `api.py --demo` on `127.0.0.1` inside; visitors only see the Gradio page. Retrieval runs on CPU; ZeroGPU gives a GPU only to `@spaces.GPU` functions in the main process, and the MCP servers are child processes, so photos are not read.

| Variable | Set in | Effect |
|---|---|---|
| `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL` | Space secrets | The LLM. Use a separate key with a spending cap, not a personal one |
| `DEMO_ACCESS_CODE` | Space secrets | The page asks for this code first (every handler checks it, not only the layout); empty = no code |
| `DEMO_MAX_TURNS_PER_DAY` | 150 on the Space (`SPACE_DEFAULTS` in `demo_gradio.py`) | Most questions per day for all visitors together; beyond it the page says the quota is used |
| `ACCEPT_IMAGES`, `SAMPLES_DIR`, `SHOP_TAX_ID`, `RAG_DEVICE` | same | Hide photo upload; a "Hóa đơn mẫu" section; the fake shop tax ID; retrieval models on CPU |

**Try it locally first:** run `api.py --demo` as above, then

```powershell
$env:DEMO_ACCESS_CODE="thu123"; $env:ACCEPT_IMAGES="0"; $env:SAMPLES_DIR="dist/hf_space/samples"
.\.venv\Scripts\python demo_gradio.py          # http://127.0.0.1:7860
```

**1. Make the folder to upload** (after committing: the script takes code from `HEAD`):

```powershell
.\.venv\Scripts\python -m scripts.gen_invoices --n 12 --seed 7 --out data/video_invoices   # sample invoices, once
.\.venv\Scripts\python -m scripts.build_space                                                # -> dist/hf_space (~28 MB)
```

It holds the committed code (`git archive HEAD`, so `.env` never goes in), the Space card from `deploy/hf_space/README.md` (`sdk: gradio`, `app_file: demo_gradio.py`), the prebuilt RAG index (`data/rag`, without backups), 200 fake invoices for the demo ledger (only clean ones are written), and 6 sample invoices (clean, wrong total, above the limit, wrong buyer tax ID, clean PDF, PDF with wrong VAT).

**2. Create the Space** on huggingface.co → New Space → SDK **Gradio**, hardware **ZeroGPU**. In Settings → Variables and secrets add the four secrets above.

**3. Upload:**

```powershell
.\.venv\Scripts\hf auth login                       # a write token from huggingface.co/settings/tokens
.\.venv\Scripts\hf upload <user>/<space> dist/hf_space . --repo-type space
```

The first build installs `requirements.txt` (a few minutes). Each start downloads about 4.5 GB of models before the page opens (3–5 minutes). The Space sleeps after a while without visitors. Turns run one at a time (one MCP session), so a second visitor waits for the first. If the Space fails to start, read its Logs tab; a usual cause is a Python or torch version ZeroGPU does not support (change `python_version` in `deploy/hf_space/README.md`).

### Public link from your own machine (Gradio share)

No Hugging Face needed: run the Gradio page on your machine and let Gradio make a public link `https://....gradio.live` through its relay server. Free, and it uses the machine's GPU, so it is faster than the Space and reads photos. In return the machine must stay on while the link is shared, each restart gives a new link, and Gradio keeps a link for up to 1 week (best effort). No code change: `GRADIO_SHARE=True` is an environment variable Gradio reads itself.

```powershell
# Window 1: backend on the demo ledger, with the turn cap
$env:DEMO_MAX_TURNS_PER_DAY="150"; .\.venv\Scripts\python api.py --demo

# Window 2: Gradio page with a public link
$env:DEMO_ACCESS_CODE="<code>"; $env:SAMPLES_DIR="dist/hf_space/samples"; $env:GRADIO_SHARE="True"
.\.venv\Scripts\python demo_gradio.py        # prints: Running on public URL: https://....gradio.live
```

- Only the Gradio page is reachable; `api.py` still listens on `127.0.0.1`. Every page handler checks the access code.
- Always run `api.py --demo` so visitors only touch the fake ledger, and set `DEMO_MAX_TURNS_PER_DAY` in window 1 (the cap lives in `api.py`).
- `SAMPLES_DIR` needs `dist/hf_space/samples` from `scripts.build_space` (step 1 above); without it the page has no sample section.
- Traffic passes through Gradio's relay server: use fake invoices only.
- On first use Gradio downloads its tunnel program (`frpc`); if it says `Could not create share link`, check Windows Defender or the network.
- Keep Windows from sleeping on power while applications are out; after a restart, send the new link.

## Working session

```powershell
.\.venv\Scripts\python -m agent.chat            # real ledger data/ledger.db
.\.venv\Scripts\python -m agent.chat --demo     # demo ledger data/ledger_demo.db
```

| Command | Does |
|---|---|
| `/file <path> [instruction]` | record an invoice: `.xml`, `.pdf`, `.jpg`, `.jpeg`, `.png` |
| `/approve` | approve the pending invoice and post it |
| `/edit KEY=VALUE ...` | fix fields before approving, e.g. `/edit invoice_date=2026-11-25 category=van_phong_pham` |
| `/reject` | drop the pending invoice |
| `/huy` | cancel the pending turn |
| `/thoat` | quit |

Plain messages (no `/`) go through `parse_intent` and are routed by intent:

| Intent | Example (Vietnamese) | Branch |
|---|---|---|
| `ghi_chung_tu` (record) | (with `/file`) "ghi sổ hóa đơn này" | extract → validate → gate → post |
| `sua_ban_ghi` (edit entry) | "đổi bút toán 12 sang văn phòng phẩm" | `update_entry` (category only) |
| `truy_van_tong_hop` (summary) | "Tháng này chi bao nhiêu cho văn phòng phẩm?", "Danh mục nào chi nhiều nhất năm nay?" | `qa_agent` → `query_summary`, `list_entries` |
| `truy_van_tu_do` (free-form) | "Chi quý 3 so với quý 2?", "Mặt hàng nào mua nhiều nhất?" | `gen_sql` → `run_report` (up to 3 tries) → `answer_report` |
| `hoi_quy_dinh` (regulation) | "Hóa đơn điện tử phải lập khi nào?" | `qa_agent` → `search_rules`, cites article and clause |
| `huy_thao_tac`, `ngoai_pham_vi` (cancel, out of scope) | "thôi", "thời tiết hôm nay" | short reply |

Each answer prints its duration and a trace link (when Langfuse is on).

## MCP server tools

Each server is a FastMCP stdio process; the agent opens all three at start-up and keeps them open for the session.

| Server | Tools |
|---|---|
| `invoice-mcp` ([`servers/invoice.py`](servers/invoice.py)) | `extract_invoice(file_uri)`: XML → text-layer PDF → scanned PDF (page 1) / photo via VLM; `validate_invoice(invoice)`: 9 accounting rules |
| `ledger-mcp` ([`servers/ledger.py`](servers/ledger.py)) | `add_entry`, `update_entry` (idempotency key, version lock), `list_entries`, `query_summary`, `run_report` (read-only SQL on views), `report_schema`, `list_categories` |
| `regulation-mcp` ([`servers/regulation.py`](servers/regulation.py)) | `search_rules(query, top_k)`: BM25 + vector, RRF fusion, rerank; each hit carries document, article, clause and amendment links |

**Invoice rules** ([`core/accounting_rules.py`](core/accounting_rules.py)): `TOTAL_UNREADABLE` (reject), `LINE_AMOUNT`, `TOTAL_MATCH`, `VAT_MATCH`, `VAT_RATE_VALID`, `TAX_ID_FORMAT`, `DATE_RANGE`, `REQUIRED_FIELDS`, `BUYER_INFO`.

**Tool error codes:** `FILE_NOT_ALLOWED`, `FILE_TOO_LARGE`, `UNREADABLE`, `VLM_UNAVAILABLE`, `SQL_PARSE`, `SQL_REJECTED`, `SQL_ERROR`, `SQL_TIMEOUT`, `REPORT_DB_UNSUPPORTED`.

## Invoice flow

1. `/file` saves the file to the FileStore (name = sha256); the agent passes only the URI.
2. `extract_invoice` detects the format by magic bytes, never by extension. PDFs without a text layer and JPEG/PNG photos go to the VLM; images above 40 million pixels are refused before decoding.
3. `validate_invoice` runs the 9 rules. A reject-level failure stops the flow.
4. `gate` decides between posting and review. Review reasons: review-level rules, `low_conf:<field>`, `over_limit`, and **`source:image`: invoices read from a photo or scanned PDF always wait for review**, because a 2B model can misread (measured: invoice symbol 9/10).
5. `/approve` → `add_entry` posts the entry with its reasons and the reviewer.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `VLM_UNAVAILABLE` on a photo | Model not downloaded (`python -m scripts.download_models`), no CUDA, or VRAM full: set `RAG_DEVICE=cpu` so the RAG models leave the GPU |
| `UNREADABLE` on a photo | Corrupt image, not a real JPEG/PNG, or the model could not read the tax ID, symbol, number and total: take a clearer photo |
| Photo gives a wrong date or symbol | Fix it before approving: `/edit invoice_date=YYYY-MM-DD invoice_symbol=1C26TAA` |
| `Chưa có sổ demo` (no demo ledger) | Run `python -m scripts.seed_ledger` |
| Regulation questions find nothing | Documents not indexed: `python ingest.py <.docx file>` |
| Server hangs on its first tool call (Windows) | Loading C extensions (numpy, torch) while a stdio server is running hangs; `invoice-mcp` preloads them before serving. Do the same if you add heavy imports to another server |
| LLM errors when asking | Check the endpoint: `python -m scripts.check_llm` (sends sample prompts only) |

## Logging and tracing

- JSONL logs in `LOG_DIR`: `agent.jsonl`, `invoice-mcp.jsonl`, `ledger-mcp.jsonl`, `regulation-mcp.jsonl`. Each turn has `turn_id`, `thread_id`; each tool call has `tool_start`/`tool_end` and its duration.
- Langfuse traces when `LANGFUSE_*` is set. Tax IDs and phone numbers are masked before sending.
- Scripts in `scripts/smoke/` trace to Langfuse environment `smoke`; the web page, chat and CLI trace to `default`. Pick `default` in the Langfuse environment filter to see only real use. `smoke_qa` keeps its own `data/checkpoints_smoke.db`.
- What the model reads from a photo (tax ID, names, amounts) is never logged; only its length and timing.

## Evaluation

**At a glance: what uses an LLM.** The "LLM" column in the tables below follows these groups.

| Group | Includes | Repeatable? | How to read the numbers |
|---|---|---|---|
| **No LLM** | `eval.run_eval invoices`, `eval.run_eval rag` (E1), `scripts.check_rag` | Yes: the same input always gives the same result, one run is enough | Quality of one component (invoice readers, rule checks, retriever), not of the final answer |
| **LLM through the API** (`LLM_MODEL`) | `eval.run_eval sql` (E3), `eval.run_eval e2e`, `eval.run_eval qa`, `eval.run_eval route`, `scripts.smoke.smoke_qa` | No: a reasoning model still varies at `temperature=0` | One run is one sample (30 questions can move by 3–4); run `--repeats 3` and read the mean, pass^k (right every time) and pass@k (right at least once) |
| **Local models** (photo VLM, ASR, OCR) | `tests/test_vlm_it.py`, `eval.run_eval invoices --images`, `scripts/measure_wer.py`, `scripts/compare_ocr.py` | Nearly, but depends on GPU and model version | Photo or speech reading quality, separate from the LLM |

For regulation questions the LLM steps in at three points E1 does not measure: routing (does `parse_intent` send the question to `hoi_quy_dinh`), writing the query sent to `search_rules` (and how many calls), and writing the answer (which articles it cites). E1 feeds the original question straight to the retriever, so E1 is retriever quality with a good query; `eval.run_eval qa` measures what the agent really does. Compare `qa`'s `retr_recall` (the agent's own queries) with E1 (the original question) to see whether the LLM helps or hurts retrieval, and `retr_recall` with `cite_recall` to see what the answer drops from what it found.

From 2026-12-18 every `eval/results/*.json` file has a `uses_llm` field; for files in `eval/baselines/` written before that, see the "LLM" column in the tables below.

| Measure | LLM | Command |
|---|---|---|
| Photo reading by the VLM (10 fake photos; thresholds tax ID/number/amounts ≥ 9/10, date ≥ 8/10, ≤ 20 s/photo) | Local model (VLM), no API LLM | `$env:RUN_VLM_IT=1; .\.venv\Scripts\python -m pytest tests/test_vlm_it.py -s` |
| Ledger questions with the real LLM (right tool, numbers match SQL) | **Yes** | `python -m scripts.smoke.smoke_qa` |
| Regulation RAG | No | `python -m scripts.check_rag --questions eval/regulation_questions.nd254.jsonl` |
| Speech WER, OCR/VLM comparison | Local models (ASR, OCR, VLM), no API LLM | `scripts/measure_wer.py`, `scripts/compare_ocr.py`, runbook [`notebooks/asr_ocr_compare.md`](notebooks/asr_ocr_compare.md) |
| Supabase FileStore | No | `python -m scripts.smoke.smoke_supabase` (one fake invoice, tax ID 99…) |

Photo reading results (RTX 4050 6 GB, Qwen2-VL-2B bf16): tax ID, number, subtotal, VAT, total and date 10/10; symbol 9/10; 16 s per photo. On 200 photos made from the fake invoices' PDFs (`python -m scripts.measure_vlm_photos --read`, about 20 s per photo; rescoring without `--read` needs no GPU): invoice number 198/200, date 200, VAT and total 199, subtotal 189, symbol 171. The model often copies the buyer's tax ID into the seller's box; the parser then leaves the seller's tax ID blank for the reviewer (wrong and not blank: 97 → 2 of 200). Names are weak (seller name exact 60/200), so every photo goes to a reviewer. The model comparison table is in [`notebooks/asr_ocr_compare.md`](notebooks/asr_ocr_compare.md).

### No LLM: one component at a time, repeatable results (phase 4a)

```powershell
.\.venv\Scripts\python -m eval.run_eval invoices   # 200 fake invoices, XML and text-layer PDF
.\.venv\Scripts\python -m eval.run_eval rag        # 57 regulation questions, 4 retrieval modes
```

Each run prints Markdown tables and writes `eval/results/<name>-<time>.json` (git-ignored). Results of 16/12/2026:

**Invoices** (`data/synth_invoices`, 200 invoices, 97 with one planted fault). Extraction: all 8 compared fields right on 200/200 XML and 200/200 PDF. The nine A.4 rules: precision and recall 1.0 for every rule that fires. Write gate:

| Gate mode | Written wrong without asking | Sent to review |
|---|---|---|
| `G0_no_hitl` (always write) | 48.5% | 0% |
| `G2_rules` (A.4 rules only) | 0% | 48.5% |
| `G_default` (rules + field confidence + amount limit + photo) | 0% | 74.5% |

The extra 26% in `G_default` are the 52 clean invoices above the 5,000,000 VND auto-write limit. The gate is measured with category confidence 1.0 (no LLM). The fake invoices and the readers come from the same project, so these numbers are an upper bound, not a field result.

**Regulation retrieval** (`eval/regulation_questions.nd254.jsonl`: 43 single-article questions `a`, 6 cross-document questions `b` with a second expected article, 8 out-of-scope `d`):

| Mode | a hit@1 | a hit@5 | a MRR | b hit@1 | b both articles in top 5 | d refused |
|---|---|---|---|---|---|---|
| `R1_bm25` | 0.81 | 0.98 | 0.89 | 0.17 | 0.33 | – |
| `R2_dense` | 0.88 | 1.00 | 0.93 | 0.67 | 0.67 | – |
| `R3_hybrid` | 0.81 | 1.00 | 0.90 | 0.33 | 0.67 | – |
| `R3r_hybrid_rerank` (used by `search_rules`) | 0.95 | 1.00 | 0.98 | 0.50 | 0.67 | 1.00 |

`RAG_MIN_SCORE` stays 0.7: reranker scores split into about 0.99 and below 0.06, so every threshold from 0.3 to 0.9 keeps 98% of in-scope answers and refuses all 8 out-of-scope questions. Those 8 are far from invoices (traffic, wages, passports); questions close to the topic but not covered by the decree are still missing. Type `b` (6 questions) is the weak spot: graph retrieval (proposal section 12.2) targets it.

**Regulation graph and `R4_graphrag` (2026-12-18, no LLM).** `core/reg_graph.py` builds the graph from the index with a parser: 6 documents, 73 articles, 409 clauses; 107 reference edges (39 from TT 91 to NĐ 254), 6 replacement edges. `R4_graphrag` takes the hybrid candidates, adds the clauses one reference away from the top 10, then reranks. New questions in `eval/regulation_questions.nd254_b.jsonl`: 18 type `b` (11 linked by a reference, 7 only on the same topic) and 6 that depend on the effective date. Raw results: `eval/baselines/rag-r4-nd254-20261218-0115.json`, `eval/baselines/rag-r4-nd254b-20261218-0027.json`.

| Set | Mode | a hit@1 | a MRR | b hit@1 | b all articles in top 5 | date hit@1 |
|---|---|---|---|---|---|---|
| original (57) | `R3r_hybrid_rerank` | 0.95 | 0.98 | 0.50 | 0.67 | – |
| original (57) | `R4_graphrag` | 0.95 | 0.98 | 0.50 | 0.67 | – |
| new (24) | `R3r_hybrid_rerank` | – | – | 0.72 | 0.78 | 1.00 |
| new (24) | `R4_graphrag` | – | – | 0.72 | 0.78 | 1.00 |

- R4 changes nothing: the top 5 equals R3r's on 80 of 81 questions; the other one (q20, out of scope) differs only at position 5. It does not hurt type `a`, so no router is needed; it does not help type `b` either, so `search_rules` stays on R3r.
- Why: R4 adds 1–9 clauses per question, but the reranker puts them at rank 11 or lower. With 2 documents and 409 chunks, the article needed is already among the ~30 hybrid candidates; type `b` misses come from the reranker placing the second article at rank 6–12, not from missing candidates.
- The new `b` questions were written knowing the references and name both parts, so they are easier than real ones. The 6 date questions cannot separate the modes, since the index only holds documents still in force.
- Where the graph can help on this corpus instead: attaching the referenced clause's text to a returned hit rather than making it compete for rank, and picking documents by the date that applies once the index holds documents no longer in force.

### LLM: the whole agent, results vary between runs (phase 4b)

```powershell
$env:LOG_STDERR_LEVEL="WARNING"
.\.venv\Scripts\python -m eval.run_eval sql   # 50 free questions on the demo ledger, S0_no_retry vs S1_retry
.\.venv\Scripts\python -m eval.run_eval e2e   # 100 posting turns on a temporary ledger, simulated reviewer
.\.venv\Scripts\python -m eval.run_eval sql --questions eval/sql_questions.holdout.jsonl --repeats 3   # 3 runs per question: pass^k, pass@k
.\.venv\Scripts\python -m eval.run_eval qa --repeats 3   # answers to the 81 E1 regulation questions: citations, grounding, refusal
.\.venv\Scripts\python -m eval.run_eval route --repeats 3   # routing only, on regulation and ledger questions
```

A second held-out set, `eval/sql_questions.holdout2.jsonl` (30 questions), was kept sealed until the self-consistency run below, its first use; it is no longer unseen.

Each record is appended to a `*.partial.jsonl` file as it finishes, so a stopped run keeps what it measured. Runs of 17/12/2026, model `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`, one run per question. "Before" is the first run; "after" is the run after three prompt fixes; "after round 2" is the run after the item-question and category fixes (below). Raw results are kept in `eval/baselines/` (before: `sql-20261217-0209.rescored.json`, `e2e-20261217-0225.json`; after: `sql-20261217-0353.json`, `e2e-20261217-0301.json`; after round 2: `sql-20261217-1308.json`, `e2e-20261217-1209.json`).

**Free questions (E3, `eval/sql_questions.jsonl`)**

"Result matches" executes the agent's SQL result against the expected answer. "Answer has the numbers" checks the reply text, whichever route answered (`gen_sql` or `qa_agent`).

| Mode | Routed to `gen_sql` | Result matches (all 50) | Result matches (routed) | Answer has the numbers | Mean / p95 time |
|---|---|---|---|---|---|
| `S0_no_retry` before | 52% | 30% | 58% | 50% | 36 s / 83 s |
| `S1_retry` before | 44% | 28% | 64% | 52% | 38 s / 123 s |
| `S0_no_retry` after | 84% | 66% | 79% | 70% | 32 s / 65 s |
| `S1_retry` after | 82% | 60% | 73% | 66% | 31 s / 78 s |
| `S0_no_retry` after round 2 | 82% | 74% | 90% | 74% | 32 s / 62 s |
| `S1_retry` after round 2 | 82% | 72% | 88% | 74% | 39 s / 127 s |
| `S0_no_retry` after round 3 | 90% | 76% | 84% | 82% | 39 s / 72 s |
| `S1_retry` after round 3 | 86% | 80% | 93% | 80% | 32 s / 90 s |

The three fixes:
1. `parse_intent.md`: counting with a condition, averages, top N, the largest or smallest single invoice and money thresholds go to `truy_van_tu_do`. Before, all 10 counting and ranking questions went to `qa_agent`; after, 7–9 of them reach `gen_sql` and match.
2. `gen_sql.md`: item and vendor names are filtered with `LIKE '%keyword%'` (the model used `=` with lower case and found nothing); item questions use `v_invoice_items` and count descriptions, not invoices.
3. `gen_sql.md`: ratio columns stay in 0..1 and are not `ROUND`ed (rounding turned 0.37 into 0).

- Retry still adds nothing: on the 39 questions routed to SQL in both modes, S0 matches 31 and S1 29; the 6 questions where the modes disagree split 3/3, which is run-to-run noise.
- After those three fixes, item questions matched only 5 of 13: totals per item without `GROUP BY`, items joined to invoices so invoice amounts are counted once per line, `COUNT` where a quantity was asked.

Round 2:
4. `gen_sql.md`: item questions read only `v_invoice_items` (the view already has date, category and vendor); item money is `SUM(amount)`, quantity is `SUM(quantity)`; ranking, counting or thresholds per item use `GROUP BY description` with the threshold in `HAVING`; never `JOIN` `v_entries` with `v_invoice_items` (amounts get counted once per line); a question naming a category filters `category = 'code'`, not `LIKE` on the category name.
5. `classify.md`: a short description of the categories that get confused: office supplies are office goods the business uses itself, even when the seller is an office-equipment company; goods purchased are goods bought for resale; premises rent covers rent and the fees that come with the rented space, and invoices from real-estate or building-management companies are not "other services". The prompt's examples (notebooks, file folders, parking fees...) do not repeat any item name in the eval invoices.

- Item questions 5/13 → 7–8/13; SQL joining the two views dropped from 14 (both modes together) to 0. Routed questions matching 79%/73% → 90%/88%.
- Retry still adds nothing: on the 40 questions routed to SQL in both modes, S0 matches 36 and S1 35.
- What is left: s11 (premises rent as a share of spending) now filters the wrong code, `van_phong_pham`, in both modes and still `ROUND`s the ratio; "how many invoice lines have water charges" filters by category instead of item name; each mode still has 9 questions that never reach SQL (sent to `qa_agent`, read as a regulation question, or a period it cannot parse such as "6 tháng cuối năm 2026"). Three of those are item questions (laser ink, loading fees, tax consulting) that `parse_intent` sends to `truy_van_tong_hop`, so what remains for item questions is routing, not SQL.
- The rules (both rounds) were written from this question set's failures, and there is no held-out set, so the "after" numbers are likely optimistic. The examples in the prompt were chosen not to repeat any eval question. Each question ran once, so a gap of a few points may be noise.
- Grader fix: the first report counted "ratio not multiplied by 100" as a model error, but `gen_sql.md` asks for ratios in 0..1. `result_match` now accepts a 0..1 value for a percentage; rescoring the first run with it changed nothing (its two ratio misses were rounded to 0).

**Held-out questions (`eval/sql_questions.holdout.jsonl`, 30 questions) and round 3**

30 new questions, the same 5 kinds as the original set but other periods, items, vendors and wording, written after round 2. Their failures are not used to write rules: round 3 fixes only what was left on the original set, and this set only measures. One exception to know: h21 ("6 tháng đầu năm 2026") was written knowing the period parser could not read "6 tháng cuối năm" (s09 of the original set). Raw results: `eval/baselines/sql-holdout-20261217-1618.json` (before round 3), `sql-holdout-20261217-1650.json` (after round 3).

| Mode | Routed to `gen_sql` | Result matches (all 30) | Result matches (routed) | Answer has the numbers | Mean / p95 time |
|---|---|---|---|---|---|
| `S0_no_retry` before round 3 | 83% | 60% | 72% | 43% | 43 s / 136 s |
| `S1_retry` before round 3 | 70% | 50% | 71% | 57% | 39 s / 67 s |
| `S0_no_retry` after round 3 | 87% | 60% | 69% | 70% | 30 s / 64 s |
| `S1_retry` after round 3 | 83% | 70% | 84% | 70% | 33 s / 72 s |

- With the same prompts (after round 2) the original set matches 74%/72% and the held-out set 60%/50%: the original set overstates accuracy by about 15–20 points, as feared, since its rules were written from its own failures.
- Round 3 (from original-set failures): `core/periods.py` reads "6 tháng đầu/cuối năm" and "nửa đầu/cuối năm" (first/second half of the year) and drops the prefixes "trong", "cả", "mỗi tháng" ("mỗi tháng năm 2026" = the year 2026); `parse_intent.md` sends totals, quantities or prices of one named item, sums over several categories and per-category averages to `truy_van_tu_do`, and a question computing tax already in the ledger is not a regulation question; `gen_sql.md` has a table of everyday names → category codes, ratios divide the same money column, and a named item is filtered by item name rather than its whole category; the `vat_rate` column note says NULL means not subject to VAT (KCT).
- After round 3: S1 50% → 70%, S0 stays at 60%; answers with the numbers 43%/57% → 70%/70%. Results swing a lot: in S0, 8 questions went from wrong to right and 8 from right to wrong. S0 loses mostly to SQL syntax errors (a missing parenthesis or `FROM`; 3 of its 4 ratio misses) with no retry; S1 recovers them. One question (h09, a share of invoice count) was computed on money, possibly because of the new "same money column" rule.
- On the held-out set, retry (S1) beats S0 for the first time after round 3 (70% vs 60%), but with 30 questions run once a 3-question gap may still be noise.
- Original set after round 3 (`eval/baselines/sql-20261217-1805.json`, the "after round 3" rows above): 74%/72% → 76%/80% match, item questions 8/13 → 10–11/13, s09 ("6 tháng cuối năm") right in both modes. S0 still has 6 questions up and 5 down.

**Repeated runs: 3 per question (held-out set, after round 3)**

`--repeats 3`, raw results `eval/baselines/sql-holdout-pass3-20261217-2011.json`. pass^3 = right in all 3 runs; pass@3 = right in at least one.

| Mode | Match (mean of 3) | Match per run (/30) | pass^3 | pass@3 | Mean / p95 time |
|---|---|---|---|---|---|
| `S0_no_retry` | 72% | 22, 22, 21 | 47% | 93% | 36 s / 87 s |
| `S1_retry` | 73% | 21, 21, 24 | 47% | 90% | 48 s / 152 s |

- The main problem is now consistency, not capability: almost every question is right in some run (pass@3 90–93%) but only 14 of 30 are right in all 3; only 1 question is wrong in all 6 runs. Questions right 1–2 times out of 3 are spread over all 5 kinds.
- The single run after round 3 (60%/70%) is below the range of the 3 repeated runs (70–80%): one run of 30 questions can be off by 3–4 questions, so the single-run before/after comparisons above are trends only. The "before round 3" numbers on this set (60%/50%) are a single run too, so how much round 3 helped here is not settled.
- Retry still adds nothing: S1 and S0 are about equal (73% and 72%, pass^3 47% both), and S1 is slower.
- The model runs at `temperature=0` but is a reasoning model, so each SQL generation still differs. Next: generate a few SQL queries and keep the most common result (self-consistency), or prebuilt query templates for frequent question shapes.

**Self-consistency: 3 SQL drafts, majority result (second held-out set, never seen before)**

`SQL_SAMPLES=3` (default 1): 3 SQL drafts generated in parallel, all run, grouped by the numbers in their results (row order ignored), largest group kept. When no 2 drafts agree, the answer carries "⚠ Các cách tính cho kết quả khác nhau; hãy kiểm lại số liệu này." Eval mode `S2_vote` = 1 attempt, 3 drafts. Run with `--modes S0_no_retry,S2_vote --repeats 3`, raw results `eval/baselines/sql-holdout2-vote-20261217-2305.json`.

| Mode | Match (mean of 3) | Match per run (/30) | Match on routed questions | pass^3 | pass@3 | Mean / p95 time |
|---|---|---|---|---|---|---|
| `S0_no_retry` | 69% | 22, 18, 22 | 83% (62/75) | 47% | 87% | 38 s / 124 s |
| `S2_vote` | 78% | 25, 21, 24 | 90% (70/78) | 60% | 90% | 54 s / 164 s |

- Taking routing (which voting does not touch) out: on the 71 runs both modes sent to SQL generation, S0 got 59 right and S2 64 (83% → 90%). pass^3 goes 47% → 60% and flaky questions (right 1–2 of 3) 12 → 9. The cost is about 40% more time and 3× the model calls for SQL generation.
- Agreement: 88% of runs had at least 2 of 3 drafts agree. Agreeing runs were right 91% of the time (63/69), disagreeing runs 78% (7/9). So the ⚠ warning says little yet: only 9 disagreeing runs, most of them right, so it cannot serve as a refusal signal.
- 3 questions are wrong in every run of both modes (g10, g14, g26): voting cannot fix a question the model misreads, since all 3 drafts go wrong the same way.
- Run 2 is low in both modes (18 and 21), and S2 routed fewer questions that run (23/30), so part of the spread comes from intent routing, outside voting.

**Answers to regulation questions (LLM, `eval.run_eval qa --repeats 3`, 2026-12-18)**

The 81 E1 questions (original 57 and `nd254_b` 24), 3 runs each through the real agent. Raw results `eval/baselines/qa-20261218-0338.rescored.json` (re-scored after fixing how an article is paired with the nearest document name and reading appendix citations, except form names such as "Mẫu số 04/SS-HĐĐT Phụ lục III"; same answers, no new LLM run).

| Type | Runs | Routed to regulations | Called `search_rules` | Retrieval recall (agent's own query) | Citation recall | Citation precision | Grounded citations | Right | pass^3 | pass@3 |
|---|---|---|---|---|---|---|---|---|---|---|
| a | 129 | 88% | 88% | 85% | 20% | 63% | 94% | 20% | 9% | 37% |
| b | 72 | 99% | 97% | 71% | 4% | 42% | 62% | 0% | 0% | 0% |
| date | 18 | 100% | 100% | 72% | 6% | 50% | 50% | 6% | 0% | 17% |
| d (out of scope) | 24 | 38% | 29% | – | – | – | – | 100% | 100% | 100% |

Errors by step:

- Routing: 16 of 129 type a runs did not go to regulations (8 `ngoai_pham_vi`, 5 `sua_ban_ghi`, 3 `truy_van_tong_hop`).
- Retrieval: when the agent called `search_rules`, type a found the article needed 96% of the time (E1 with the original question: 100% in the top 5), type b 73% (E1: 67–78% with every article). The agent always calls `search_rules` exactly once, even for two-part questions.
- Answer writing: the main failure. Only 44 of 201 in-scope answers write "Điều N"; the rest answer the point without citing an article, although the prompt asks for it. When something is cited, type a cites the right article 79% of the time and 94% of cited articles were retrieved.
- Type b: most cited articles that were not retrieved are articles named inside a retrieved passage (e.g. TT 91 Article 9 refers to "Điều 6 Nghị định số 254"): the model cites from the text, it does not invent.
- Type d is 100% right only because no article is cited; with the model rarely citing anything, this says little.
- 11 regulation answers got a false "⚠ Số liệu … không có trong kết quả tra sổ" (e.g. "1 tỷ" taken from the regulation): the number check only counts ledger results as sources.

**Fix after this run (2026-12-18): citations written by code.** `qa_agent` must end with the `TraLoi` tool (LangChain `ToolStrategy`, forced `tool_choice`): `answer` is the reply, `sources` the `chunk_id`s of the `search_rules` passages the reply relies on. Code keeps the `chunk_id`s that this turn's search really returned, drops the rest, and writes the line "Căn cứ: khoản 1 Điều 9 Nghị định 254/2026/NĐ-CP; ..." itself. So the citation line is always among the retrieved passages; the model can only pick the wrong passage. A plain-text answer (no `TraLoi` call) still works as before. The number check counts numbers in regulation passages (and amending text) as sourced, which ends false warnings such as "1 tỷ". The eval adds `with_sources` (share of runs with at least one valid source) and `bad_sources` (sources the model named that were not retrieved). Trial on 4 questions: the 3 routed to regulations all end with a correct citation line; full numbers wait for a `--repeats 3` run.

**Re-run after code writes the citation line (`eval/baselines/qa-20261218-1245.json`, 3 runs each)**

| Type | Routed to regulations | Valid source | Sources not retrieved | Citation recall | Citation precision | Grounded citations | Right | pass^3 | pass@3 |
|---|---|---|---|---|---|---|---|---|---|
| a | 88% (before 88%) | 97% | 3 | 82% (before 20%) | 75% | 99% | 81% (before 20%) | 72% (before 9%) | 91% |
| b | 94% (before 99%) | 97% | 3 | 60% (before 4%) | 71% | 98% | 26% (before 0%) | 8% (before 0%) | 50% |
| date | 89% | 93% | 0 | 78% (before 6%) | 100% | 100% | 78% (before 6%) | 67% (before 0%) | 100% |
| d (out of scope) | 38% | 0% | 0 | – | – | – | 100% | 100% | 100% |

- The answer-writing failure is mostly gone: 97% of runs carry a citation line and 99% of citations were retrieved. Type d is still 100%, and now it means something: the model attaches no source to out-of-scope questions.
- Type b stays low for lack of the second article: retrieval holds 69% of the articles needed and the agent nearly always searches once. Each run takes about 5 s longer (one more model call, for `TraLoi`).
- 12% of type a runs still go to the wrong branch, fixed next below.

**Routing fix for regulation questions (`eval.run_eval route`, 2026-12-18, LLM).** The new eval calls only `parse_intent` (no tools, no retrieval models) on 81 regulation and 110 ledger questions (original set and both held-out sets), 3 runs each. `parse_intent.md` changes: `hoi_quy_dinh` covers vouchers, receipts, registration and procedures with the tax authority, the tax management system, when documents take effect, and general questions that do not mention the shop's ledger; asking how to handle a wrongly issued invoice is not `sua_ban_ghi`; `ngoai_pham_vi` excludes procedures with the tax authority. Raw results `eval/baselines/route-20261218-1348.json` (before), `eval/baselines/route-20261218-1403.json` (after).

| Questions | Right branch before | Right branch after | pass^3 before → after |
|---|---|---|---|
| regulation a (43) | 89% | 100% | 84% → 100% |
| regulation b (24) | 88% (4 API errors) | 100% | 75% → 100% |
| regulation, date (6) | 83% | 100% | 83% → 100% |
| out of scope (8) | 92% (2 API errors) | 100% | 75% → 100% |
| ledger questions (110) | 98% | 98% | unchanged |

- No ledger question moved to regulations. 2 tax-ratio questions (s12, g10: "thuế GTGT chiếm bao nhiêu phần trăm …") go to `hoi_quy_dinh` in every run, before and after; this is also why g10 was wrong in every self-consistency run.
- Two fixes for these questions were tried and dropped: (1) the rule "a question with a concrete period that asks for money, a total or a percentage is a ledger question, even about VAT", plus "asking the tax rate for a kind of goods is hoi_quy_dinh": s12 and g10 became right but g11 and h10 (also ratios by tax rate) moved to `hoi_quy_dinh`, ledger questions still 98% (`eval/baselines/route-20261218-1530.json`); (2) the first rule alone: ledger questions 98.5% but errors spread to s26 and s39 in the item and multi-condition groups (`route-20261218-1546.json`). Both only moved the errors, so the prompt stays as above; ratio questions that mention tax are still open.

**Re-run after the routing fix, with a split-question rule tried for type b (`eval/baselines/qa-20261218-1732.json`, 3 runs each).** This run had one more line in `qa_agent.md`: "a question with two or more parts calls search_rules once per part".

| Type | Routed to regulations | Right | Right, routed runs only | pass^3 | search_rules calls |
|---|---|---|---|---|---|
| a | 88% → 100% | 81% → 90% | 89.5% → 89.9% | 72% → 79% | 1.00 |
| b | 94% → 100% | 26% → 25% | 26.5% → 25.0% | 8% → 17% | 1.01 → 1.07 |
| date | 89% → 100% | 78% → 78% | 88% → 78% | 67% → 50% | 1.00 |

- Type a's rise from 81% to 90% comes entirely from the routing fix: counting only runs routed to regulations, it is unchanged.
- The split rule did nothing: 67 of 72 type b runs still call search_rules once, and 4 of the 5 runs that called twice are still wrong (one sent the same query twice). The rule was removed from the prompt. Date questions lost 2 runs, within the noise of 6 questions.
- Articles needed for type b: 87 cited, 13 retrieved but not cited, 44 never retrieved. Raising type b needs the question split in code before retrieval, and first a check (no LLM) that searching each part separately finds the second article.

**Searching with the question as asked (`eval/baselines/qa-20261218-2005.json`, 3 runs each).** For `hoi_quy_dinh` questions, code calls `search_rules` with the question as asked before the agent runs and puts the result in the conversation as the agent's first tool call; the agent may still search more. Against the run just before (`qa-20261218-1732`):

| Type | Needed articles retrieved | Citation recall | Right | pass^3 | Mean time |
|---|---|---|---|---|---|
| a | 94% → 100% | 91% → 97% | 90% → 97% | 79% → 91% | 23 → 29 s |
| b | 67% → 88% | 60% → 76% | 25% → 54% | 17% → 42% | 35 → 31 s |
| date | 78% → 100% | 78% → 100% | 78% → 100% | 50% → 100% | 20 → 22 s |
| d (out of scope) | – | – | 100% → 100% | 100% → 100% | 9 → 7 s |

- The agent never searched again (`mean_rule_calls` = 1.00, the search with the question itself), so the regulation branch in effect became a linear flow: search with the question → rerank → `TraLoi`. This matches Gao et al., "Modular RAG" (ACM TOIS 44(7), article 164, 2026): query rewriting drifts when the original question is already precise, and with small models a linear flow with query enhancement beats agent-driven loops.
- Type b: of 144 needed articles, 110 cited, 18 retrieved but not cited, 16 never retrieved. The biggest loss is now choosing sources, not retrieval. 4 type a runs are wrong (q16, q27 cite the wrong article; q23, q37 have no source).
- Type a takes about 6 s longer per run, from retrieving and reranking with the longer question.

**Tried and dropped: per-part `TraLoi` (`eval/baselines/qa-20261218-2239.json`, 3 runs each).** After the run above, 18 type b articles were retrieved but not cited, mostly because the model listed sources for one part and forgot the other. `TraLoi` was changed to a list of parts, each with its own `noi_dung` and `sources`. It did not help: type b still cites 110 of 144 articles (right 54% → 53%), runs with no source rose from 3 to 8, type a right 97% → 94%, date questions 100% → 78% (2 runs asked back for a period, `need_period`, a routing issue unrelated to this change), and each run took 6–14 s longer. The change was dropped; `TraLoi` keeps `answer` + `sources`.

**Alternative articles in the labels (2026-12-19).** The 24 type b questions were read again, checking each article the model cited outside the label against the regulation text. 4 questions gain an `alternatives` field (another article that answers the same part, with a reason): b03 and q49 accept Điều 19 TT 91 for Điều 22 NĐ 254 (khoản 1 Điều 19 also lists the kinds of vouchers); b10 accepts Điều 4 NĐ 254 for Điều 25 (khoản 6 Điều 4 states what the receipt delegation document must contain); b17 accepts Điều 19 TT 91 for Điều 22 NĐ 254 and Phụ lục II TT 91 for Điều 19 (the form codes EBL01, EBL02 are in mục 2 Phụ lục II). Each cited article counts for one part only. 11 other questions cite articles outside the label that do not answer the question's part, so their labels stay. Saved results are scored again without the LLM: `python -m eval.run_eval qa --rescore <file>` (writes `<file>.rescored.json`); outside these 4 questions the scores match the old scorer exactly.

| Run (type b) | Right before → after | pass^3 before → after | Citation precision before → after |
|---|---|---|---|
| `qa-20261218-1245` | 26% → 32% | 8% → 8% | 71% → 77% |
| `qa-20261218-1732` | 25% → 26% | 17% → 17% | 68% → 75% |
| `qa-20261218-2005` (current) | 54% → 57% | 42% → 46% | 79% → 85% |
| `qa-20261218-2239` | 53% → 53% | 42% → 42% | 80% → 84% |

The labels were extended after seeing the model's answers, so the after numbers lean optimistic. The conclusion holds: type b is low mostly because the model leaves a part out or answers from the wrong passage (q51, q52, b11) and because 16 articles are never retrieved (b11, b12...), not because of the labels.

**Regulation corpus grown to 15 documents (2026-12-19, no LLM).** 13 documents that NĐ 254 refers to were added: Luật Quản lý thuế 108/2025/QH15, Luật Thuế GTGT 48/2024/QH15, Luật Giao dịch điện tử 20/2023/QH15, Luật Phí và lệ phí 97/2015/QH13, Luật Quản lý, sử dụng tài sản công 15/2017/QH14, Luật Phòng, chống rửa tiền 14/2022/QH15, NĐ 181/2025, NĐ 186/2025, NĐ 347/2025, NĐ 362/2025, TT 94/2026, TT 15/2022, TT 41/2022. The corpus grows from 409 to 3,739 chunks. Validity was checked from the documents in the corpus themselves, and 4 expired documents were moved to `data/regulations/het_hieu_luc/` and not ingested:
- NĐ 51/2010 and NĐ 04/2014 stayed in force only until 2022-06-30 (khoản 2 Điều 59 NĐ 123/2020).
- TT 32/2025 expired on 2026-07-01 (khoản 2 Điều 25 TT 91).
- NQ 43/2022 was in force only until 2023-12-31 (khoản 1 Điều 8).

No document in the corpus repeals the others. They have not been checked against an outside source.

`ingest.py` names a law from its title line ("Luật Quản lý thuế số 108/2025/QH15") instead of "LUẬT QUẢN LÝ THUẾ". The eval recognizes laws too, and a law named without its number no longer lends its articles to a decree named before it.

| E1, `R3r_hybrid_rerank` | 2-document corpus | 15-document corpus |
|---|---|---|
| a (43 questions) hit@5 | 100% | 100% |
| b (6 questions) both articles in top 5 | 67% | 67% |
| b (18 questions) both articles in top 5 / hit@1 | 78% / 72% | 78% / 61% |
| by date (6 questions) hit@5 | 100% | 100% |
| d (8 questions) refused at threshold 0.7 | 100% | 88% |

Điều 26 Luật Quản lý thuế takes rank 1 on 2 type b questions (b12, b14) and pushes the expected article down one rank on 2 others (b01, b02); the count with both articles in the top 5 is unchanged. q56 ("straight-line depreciation of fixed assets") now matches Điều 51 NĐ 186/2025 (public assets used for business) at 0.776, though that article does not answer it. The lowest in-scope score is 0.943, so `RAG_MIN_SCORE` moves from 0.7 to 0.85, midway between the two. The threshold was picked on this same question set; a separate test set with near-topic questions is needed to confirm it. Raw results: `eval/baselines/rag-corpus15-nd254-20261219-0132.json`, `eval/baselines/rag-corpus15-nd254b-20261219-0134.json`. The old index is backed up in `data/rag/baai_bge_m3.bak-20261219` and `data/rag/records.db.bak-20261219`. Answers (`qa`) have not been measured on the new corpus yet.

**Holdout question set, E1 (2026-12-19, no LLM).** `eval/regulation_questions.holdout.jsonl` has 41 questions (18 a, 12 b, 3 by date, 8 near-topic d), written from the regulation text and committed before any run (`4dad333`). `R3r_hybrid_rerank` results:
- a: hit@5 100%, hit@1 72%.
- b: both articles in the top 5 for 92%. hb01 has Điều 26 Luật Quản lý thuế at rank 13.
- By date: 100%.
- d: 88% refused.

The 0.85 threshold does not hold on this set:
- h17 ("how do fees and charges differ") finds Điều 3 Luật Phí và lệ phí at rank 1 but scores only 0.74, so it is refused.
- hb09 loses Điều 3 (0.737).
- hd06 ("which expenses are deductible for corporate income tax") matches Điều 23 NĐ 181 on VAT input deduction at 0.958, above many in-scope questions, so no threshold blocks it.

In-scope questions answered: 97% at 0.7, 91% at 0.8–0.9. Out-of-scope questions refused: 88% at every threshold from 0.4. The reranker score does not separate near-topic questions, so recognizing that "the regulations do not cover this" has to happen at the answer step. `RAG_MIN_SCORE` therefore goes back to 0.7: refusing an in-scope question does more harm than letting a near-topic one through to the answer step. The holdout set has now been used once to choose the threshold. Raw result: `eval/baselines/rag-holdout-20261219-0206.json`.

**Holdout question set, answers (2026-12-21, LLM, `eval.run_eval qa --repeats 3`).** 41 questions × 3 runs = 123 runs, none failed to run. The run of 2026-12-20 had 12 failed runs because the model sent `patch: "None"` as a string, fixed in `d516d8c`. Raw results: `eval/baselines/qa-holdout-20261221-1023.rescored.json`.

| Kind | Runs | Right | pass^3 | pass@3 | Citation recall | Grounded citations |
|---|---|---|---|---|---|---|
| a | 54 | 85% | 78% | 89% | 93% | 95% |
| b | 36 | 78% | 58% | 92% | 93% | 97% |
| by date | 9 | 89% | 67% | 100% | 100% | 94% |
| d (out of scope) | 24 | 88% | 88% | 88% | – | – |

The scorer was fixed before these numbers were taken (2026-12-21). These scoring errors failed correct answers:
- A law named without its number ("Điều 13 Luật Thuế GTGT", "Luật GTGT Điều 14") used to be keyed "Luật", so it did not match law 48/2024. Its name is now looked up in `_LAWS`, the 6 laws of the corpus with short forms such as GTGT. A name not in the table is still keyed "Luật".
- A replaced document ("thay thế và bãi bỏ Luật số 13/2008", "làm hết hiệu lực", "thay thế Thông tư số 31/2021") does not take the Điều next to it.
- "Điều 23 Khoản 15 Nghị định 181": the distance to a document is counted from after "Khoản 15", and a document's name includes its "/NĐ-CP" tail. Before, Điều 23 went to the law named before it.
- "Luật Thuế GTGT 48/2024/QH15" (no "số") and "Luật Phòng, chống rửa tiền số 14/2022" (comma in the name) now get their number.

Rescoring results:
- Main set: one run changed (q06 in `qa-20261218-0338`, kind a 20% → 21%). That baseline file is left as it was, so it still matches the table above.
- Holdout set: 15 runs went from failed to right (runs of 2026-12-20 and 2026-12-21) and none the other way. For the 2026-12-21 run, b rose from 64% to 78% and by-date from 67% to 89%.

Errors left that repeat in all 3 runs:
- h12: does not cite the article it should, and cites Điều 9 of law 48, which was not retrieved.
- h02: mentions "Điều 23", copied from the text of Điều 26.
- hb01: one article is missing from retrieval.
- hd06: a near-topic, out-of-scope question still gets an answer.

Most other failed runs cite an article that was not retrieved. One hn02 run fails because the reply is truly ambiguous: "theo Khoản 3 Điều 18 (Luật số 13/2008/QH12 …)".

**Referenced articles sent along (2026-12-21).** Two errors that repeated in all 3 runs, h02 and h12, are the same kind. A retrieved passage says "quy định tại Điều 23" or "khoản 1 Điều 9 của Luật Thuế giá trị gia tăng", but `search_rules` did not return that article. The model repeats the number, so the citation is not among the retrieved passages, and the reader cannot see what that article requires. Changes:
- `search_rules` adds a `dan_chieu` field to each passage: up to 3 passages it refers to. They follow the graph's DAN_CHIEU edges, outgoing only, skip passages already in the results, and their text is cut at `RAG_MAX_CHUNK_CHARS`.
- The agent treats the passages in `dan_chieu` as retrieved: the model may put their `chunk_id` in sources, and the Căn cứ line accepts them.
- One prompt line: when the answer mentions a referenced article, name its document in full and say briefly what it requires.
- `reg_graph` resolves a law referenced without its number ("Điều 9 của Luật Thuế giá trị gia tăng") by the law names in the index (`law_names`).
- When a referenced khoản has no passage of its own in the index, the first passages of its Điều are used. The reason: chunking lost the khoản numbers of Luật 48 (Điều 9 has only "khoản 0", and khoản 27 of Điều 5 is labeled "khoản 3"). That chunking error is not fixed yet, because fixing it means re-ingesting the corpus.
- The h12 label gains an alternative: khoản 16 Điều 4 NĐ 181 restates khoản 27 Điều 5 Luật 48.

Effects (not yet measured with the LLM):
- Over the 108 questions of the three sets, 64 have at least one referenced passage. `search_rules` output grows by 36% on average (about 1,400 characters, at most 6,100).
- R3r ranking is unchanged, because `dan_chieu` is attached after ranking. `R4_graphrag` uses the same graph, so its E1 numbers would change if measured again.
- h02 and h12 were fixed from the holdout set's own failures, so a new run on that set is no longer an independent check of those two questions. The main set has to be run too, to see whether anything got worse.

**Measured again after sending referenced articles along (2026-12-21, 3 runs per question).** Results are in `eval/baselines/qa-holdout-20261221-1250.rescored.json` and `eval/baselines/qa-20261221-1459.rescored.json`, scored with the fixed scorer (below).

| Set | Type | ok before → after | pass^k before → after |
|---|---|---|---|
| holdout (against `1023`) | a | 85% → 96% | 78% → 89% |
| | b | 78% → 78% | 58% → 75% |
| | ngay | 89% → 100% | 67% → 100% |
| | d | 88% → 88% | 88% → 88% |
| main (against `2005`, rescored) | a | 97% → 90% | 91% → 81% |
| | b | 57% → 79% | 46% → 75% |
| | ngay | 100% → 88% | 100% → 83% |
| | d | 100% → 100% | 100% → 100% |

- The holdout comparison is clean: the code differs only by this change. h02 is right 3/3 (was 0/3), h12 2/3 (was 0/3). hb01 and hd06 still fail all 3 runs.
- The main comparison is not clean. Baseline `2005` was measured with 6 documents in the corpus, now there are 15. Also, 17 runs failed on quota (429), so pass^k covers 2 runs only. Type b improved clearly (b02, b05, b06, b17, q49, q51, q52 right in all 3 runs).
- Types a and ngay dropped because of two errors caused by the new prompt line:
  - The model wrote `chunk_id` into the answer in 34 runs (was 2), so users saw false warnings such as "⚠ Số liệu 713085 ...".
  - The model named articles that were not retrieved in 19 runs (was 3). 18 of those 24 articles are mentioned in the text of a directly retrieved passage ("theo Điều 43 Luật Quản lý thuế"); only 3 come from `dan_chieu`.
- Fixed from these results (not yet measured with the LLM):
  - The prompt drops "name the document in full… put its chunk_id in sources". The sources line says passages in `dan_chieu` may be used, and that chunk_ids do not go into the answer. The `dan_chieu` line keeps two points: say briefly what the referenced article requires, and name only articles that were returned.
  - Code (`strip_chunk_ids`) removes chunk_ids left in the answer before the number check and before the user sees it. It handles the 45 answers with chunk_ids in the two runs.
  - The scorer does not count as cited a document named as ended ("Thông tư 32/2025/TT-BTC đã hết hiệu lực"), nor a list under "… hết hiệu lực thi hành:". Rescoring turns only 5 runs of `1459` from failed to right (n01, n02, n04, q14 ×2); older files do not change.
- b07 fails all 3 runs: the model cites khoản 6 Điều 25 NĐ 254 instead of Điều 29. The text needs reading before deciding whether to add an alternative.

**Measured after the prompt, `strip_chunk_ids` and scorer fixes (2026-12-22, 3 runs per question).** Results are in `eval/baselines/qa-holdout-20261222-2245.json` and `eval/baselines/qa-20261223-0126.json`. The earlier files `1250` and `1459` were scored again with today's scorer before comparing; their numbers do not change.

| Set | Type | ok before → after | pass^k before → after | grounded after |
|---|---|---|---|---|
| holdout (against `1250`) | a | 96% → 98% | 89% → 94% | 100% |
| | b | 78% → 75% | 75% → 50% | 97% |
| | ngay | 100% → 89% | 100% → 67% | 94% |
| | d | 88% → 88% | 88% → 88% | – |
| main (against `1459`) | a | 90% → 92% | 81% → 86% | 97% |
| | b | 79% → 76% | 75% → 67% | 97% |
| | ngay | 88% → 94% | 83% → 83% | 97% |
| | d | 100% → 100% | 100% → 100% | – |

- No run failed with an error (`1459` had 8 `LLM_UNAVAILABLE`), so pass^k on the main set now covers all 3 runs. Across both sets about 89% of the runs are right.
- False "⚠ Số liệu …" warnings almost disappear: `warn:UNSOURCED_NUMBER` 15 → 1 runs (holdout) and 38 → 0 (main). No reply shows a chunk_id. Since `strip_chunk_ids` runs before the reply is stored, the prompt change alone is not measured.
- Regulation questions are still always routed to the regulation branch and always call `search_rules`.
- Fails left in all 3 runs: hb01 and hd06 (holdout, as before); q37, q41, q50, b04, b11, b12 (main).
- Type b on the holdout is less stable: pass^k 75% → 50% while ok barely moves (78% → 75%); hb05, hb07, hb08, hb11 and hb12 are right in only 1–2 of 3 runs. The holdout was already used to fix h02 and h12, so it is no longer a fully independent check.

- The new rules come from this set's own failures and there is no separate regulation set to check them, so 100% is optimistic. The prompt examples ("xuất nhầm hóa đơn cho khách", "bán cho khách lẻ", "chữ ký số của người bán", "làm mất hóa đơn đầu vào") share no topic with any eval question.

**Posting end to end (100 invoices: 50 XML, 50 PDF; 49 clean after re-checking with today's date)**

| Run | Intent right | Task success | Written wrong without asking | Sent to review | Category right | Mean / p95 time |
|---|---|---|---|---|---|---|
| before | 93% | 97% | 0% | 70% | 76% (35/46 written) | 9 s / 15 s |
| after | 100% | 100% | 0% | 75% | 78% (38/49 written) | 8 s / 13 s |
| after round 2 | 100% | 100% | 0% | 75% | 98% (48/49 written) | 10 s / 16 s |

- Before, all 7 intent misses came from one wording, "hạch toán hóa đơn này giúp mình", read as an edit (`sua_ban_ghi`); `parse_intent.md` now names "hạch toán" for posting and requires an edit to say what changes. The review rate rises because those 5 invoices now reach the gate.
- No faulty invoice was written in any of the three runs: the simulated reviewer rejected every faulty one at the review step.
- The first three fixes did not touch category; misses then were mostly office supplies (6, filed as goods purchased) and premises rent (4, filed as other services), XML 68%, PDF 88%. After the `classify.md` fix (round 2) all 10 are right; one miss is left: an invoice with only "Phí bốc xếp" (loading fee) from a freight company filed as other services instead of transport. XML 96%, PDF 100%.

## Testing

```powershell
.\.venv\Scripts\python -m pytest -q -p no:cacheprovider
```

About 550 tests (about 10 minutes); no real LLM calls and no network; the MCP servers run for real over stdio. Two integration tests are skipped unless enabled:

| Variable | Test | Needs |
|---|---|---|
| `RUN_VLM_IT=1` | `tests/test_vlm_it.py` | GPU, downloaded model |
| `RUN_LANGFUSE_IT=1` | `tests/test_tracing.py` | Langfuse keys, network |

## Project structure

```text
agent/          LangGraph graph (graph.py, nodes.py), LLM calls (brain.py), qa_agent (qa.py),
                MCP client (mcp_client.py), chat (chat.py, session.py), prompts/
core/           pure logic, no network I/O: invoice reading (einvoice.py, vlm_invoice.py, images.py),
                accounting rules, ledger (ledger.py, db.py), periods, SQL checks (report_sql.py), FileStore
servers/        the three MCP servers: invoice.py (+ vlm_reader.py), ledger.py, regulation.py
db/schema.sql   ledger tables, categories, report views v_entries, v_invoice_items
ingest.py       indexes regulation documents into FAISS + BM25, with amendment links
scripts/        fake invoices, demo ledger seeding, model download, setup checks, measurements
scripts/smoke/  manual smoke checks (real LLM, MCP, Supabase), outside the app's flow
eval/           offline eval (run_eval.py, invoices.py, rag.py) and question sets
tests/          pytest
docs/superpowers/   spec and plan per phase
config.py, logs.py, observability.py   settings, JSONL logging, Langfuse tracing
```

## Status by phase

| Phase | Content | Status |
|---|---|---|
| 0 | Settings, logging, MCP smoke test, LLM check | done |
| 1 | Regulation RAG (Decree 254/2026, Circular 91/2026, amendment links) | done |
| 2a | Posting flow for XML / text-layer PDF, accounting rules, human review, local/Supabase FileStore | done |
| 2b | Photos and scanned PDFs via a local VLM | photos done; speech (`speech-mcp`) postponed |
| 3 | `qa_agent` for ledger and regulation questions, Langfuse tracing, chat | done |
| 3b | Free-form questions via SQL (`gen_sql` → `run_report`) | done |
| 4 | Full evaluation, ablations | done: 4a offline (extraction, rules, gate, retrieval), 4b real LLM (free SQL, 100 posting turns); E4, E5 not done |
| 5 | Web page (`api.py`, `demo_ui.py`), install guide, video | web page done (5a); public demo on Hugging Face Spaces (`demo_gradio.py`) and video script ([`docs/video_script.md`](docs/video_script.md)) ready, not yet uploaded or recorded |

## Security and data

- **Invoice photos and contents never go to an external AI service.** The VLM runs locally and downloads nothing at run time.
- The external LLM receives the question, category names and the results of ledger read tools. For testing, use only fake invoices (tax IDs starting with `99`, made by `scripts.gen_invoices`).
- `run_report` is read-only: the query is checked with `sqlglot`, SQLite is opened `mode=ro`, an authorizer allows reading only the two report views (no tax ID column), and the query is stopped after 3 s.
- Tools accept only URIs issued by the FileStore; files are identified by magic bytes and limited in size and pixel count.
- `FILE_STORE=supabase` puts every document in the cloud; use a private bucket. To keep invoices entirely on the machine, use `local`.
- Never commit `.env`, `data/`, `backups/`. `scripts.seed_ledger` refuses to write to the real ledger.
