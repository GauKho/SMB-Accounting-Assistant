# Phase 1 — Thành phần rời và RAG (Code-first) Design

## Context

- Project: Vietnamese SMB accounting agent (voice + invoice photo), proposal `D:\ai_agent\Proposal Trợ lý kế toán SMB bằng giọng nói + ảnh hóa đơn.md` (2026-12-09, 1868 lines).
- Phase 0 is implemented in this workspace (venv Python 3.11, pinned `requirements.txt`, `config.py`, `logs.py`, `observability.redact_pii`, `core/errors.py`, `scripts/check_llm.py`, MCP stdio smoke with session kept open). Evidence: `pytest -q` 11 passed, `pip check` clean, smoke client returned `{"ok": true, "echo": "hello"}` and logs contain `tool_call`/`tool_end`. The real LLM endpoint gate (P0-LLM-1/2, decision 2A) was reported by user as valid but the `model_name=` evidence line was not captured in this session.
- Workspace: `D:\ai_agent` on Windows, Python 3.11, one `.venv`, no git repo. No Docker/WSL.

## Goal

Deliver Phase 1 as runnable repository artifacts for the two proposal tracks: (a) standalone component scaffolds for ASR/OCR comparison, and (b) regulation RAG (`ingest` + `regulation-mcp.search_rules`) with tests. Heavy dataset/model execution is manual evidence (code-first choice), not auto-downloaded by code/tests.

## Why

Phase 1 de-risks the two earliest unknowns without blocking on the full agent: can we extract invoice/voice inputs reliably enough, and can we retrieve the right regulation clauses? Code-first fits this machine (no guaranteed GPU/large dataset cache) while still producing the code/contracts Phase 2 needs.

## Confirmed decisions

1. **Approach A (selected):** vertical slice matching Phase 1 deliverables only. No Phase 2 accounting rules/servers/graph; no RAG-without-MCP shortcut.
2. **Code-first execution:** dataset/model runs are manual evidence steps; code/tests do not auto-download datasets/models.
3. **Dependency scope (confirmed):**
   - Add these **pinned** packages to `requirements.txt` in Phase 1 (small/runtime-needed for code/tests): `greenlet==3.5.6` (required so `langchain_classic.indexes.SQLRecordManager` import path works with `SQLAlchemy==2.1.10` in this env), `rank-bm25==0.2.2`, `jiwer==4.0.0`, `pypdf==7.3.1`, `python-docx==1.2.0`.
   - Do **not** add `sentence-transformers`/torch to default `requirements.txt` in Phase 1 (large, platform-specific). Real embedding/reranker/model runs require a manual extra install documented by the Phase 1 README/scripts; Phase 1 automated tests mock embeddings/reranker/FAISS/model loading.
   - Keep existing Phase 0 pins unchanged unless a verified compatibility issue requires a pin change (record evidence).
4. **OCR comparison pipeline shape (confirmed):** `scripts/compare_ocr.py` uses an **adapter interface for both A and B**.
   - Pipeline A default recipe (documented): OCR text extraction (e.g. PaddleOCR/VietOCR, external) -> LLM JSON structuring via configured OpenAI-compatible endpoint.
   - Pipeline B: VLM adapter (local command/HTTP/model id config).
   - No PaddleOCR/VLM bundled in default deps; adapters fail clearly when missing.
5. **Ingest/chunk contract (default chosen by builder check, confirmed):** `split_dieu_khoan(text, *, source, van_ban, max_chars)` returns chunk records containing `chunk_id`, `text`, `van_ban`, `dieu`, `ten_dieu`, `khoan`, `source`, and optional `extra` (e.g. `sua_doi_boi`, `diem`). `python ingest.py <path>` derives `source` from filename stem and derives `van_ban` from document header / fallback to `source`; unsupported/missing structure fails clearly.

## Non-goals (Phase 1)

- No `speech-mcp`, `invoice-mcp`, or `ledger-mcp` product servers.
- No LangGraph graph/state/router/`qa_agent`/SQL branch.
- No `core/accounting_rules.py` / `validate_invoice` logic (Phase 2).
- No FastAPI/Streamlit/UI, no Langfuse wiring, no real invoice/user data.
- No automatic download of MC-OCR/VIVOS/FOSD/models in tests or normal imports.
- No fine-tuning.
- No forced `sentence-transformers`/torch install in default pinned requirements.

## Scope

### 1) Core schemas (`core/schemas.py`)

Pydantic models used by MCP contracts and later phases. Minimal, explicit, no LLM calls.

- `InvoiceLine`: `description: str`, `quantity: float | None = None`, `unit_price: int | None = None`, `amount: int | None = None`, `vat_rate: float | None = None`, `confidence: float = 0.0`.
- `Invoice`: `seller_name: str | None = None`, `seller_tax_id: str | None = None`, `buyer_name: str | None = None`, `buyer_tax_id: str | None = None`, `invoice_number: str | None = None`, `invoice_date: str | None = None` (ISO `YYYY-MM-DD`), `currency: str = "VND"`, `subtotal: int | None = None`, `vat_amount: int | None = None`, `total_amount: int | None = None`, `lines: list[InvoiceLine] = Field(default_factory=list)`, `source_uri: str | None = None`, `sha256: str | None = None`, `confidence: float = 0.0`, `notes: str | None = None`.
- `CheckResult`: as A.4 (`code: str`, `failed: bool`, `severity: Literal['review','reject']`, `detail: str | None = None`).
- `Entry`: `id: str | None = None`, `invoice_id: str | None = None`, `category: str`, `amount: int`, `vat_amount: int | None = None`, `entry_date: str`, `vendor: str | None = None`, `version: int = 1`, `idempotency_key: str | None = None`.

Rules:
- Money is integer VND (`int`).
- Keep names aligned with proposal A.3/A.4/A.5 where specified; extra fields only when safe.
- No business-rule validation beyond Pydantic shape/types (business rules are Phase 2).

### 2) RAG core (`core/rag.py`)

Pure Python module (no MCP server, no model loading, no FAISS index I/O).

- `normalize_text(text: str) -> str` — `unicodedata.normalize("NFC", text)`.
- `build_chunk_id(source: str, dieu: str | int, khoan: str | int, suffix: str | None = None) -> str` — stable ID (`ND70_2025:4:2`, optional `:a`).
- `split_dieu_khoan(text: str, *, source: str, van_ban: str, max_chars: int) -> list[dict]` — normalize NFC, split by Điều/Khoản; include context-rich `text` (`{van_ban}, Điều {dieu} ({ten_dieu}), Khoản {khoan}: ...`). No overlap. Long Khoản splits by point (a,b,c...) then sentence boundary; each part keeps same heading and gets suffix in `chunk_id`.
- `tokenize_vi(text: str) -> list[str]` — NFC lowercase syllable tokens + adjacent bigrams (`hóa_đơn`) per A.10/A.12.
- `rrf(*ranked_lists: list[dict], c: int = 60) -> list[dict]` — fuse by `chunk_id`; return docs ordered by fused score.

Rules:
- Deterministic for same input.
- No network/model calls.

### 3) Ingest CLI (`ingest.py`)

CLI: `python ingest.py <path>` (repo root). Implements A.12.

- Load settings (`embed_model`, `vector_store_dir`, `rag_max_chunk_chars`).
- Read input (`.txt`/`.md` required; `.pdf`/`.docx` supported when deps available; clear error otherwise).
- Derive `source` from filename stem; derive `van_ban` from first heading/line fallback to source.
- Build chunks via `core.rag.split_dieu_khoan`.
- Load/create FAISS store in `data/rag/<model-slug>/` and `SQLRecordManager` in `data/rag/records.db` (`namespace rules/<model-slug>`).
- Index with `index(..., cleanup="incremental", source_id_key="source", key_encoder="sha256")`.
- Save FAISS, then bump `corpus_version` after successful save.
- Print JSON summary to stdout: `{"source","model","num_added","num_updated","num_skipped","num_deleted","chunks"}`.

Rules:
- No MCP/agent. No stdout noise other than final JSON.
- Local-only deserialization for project-owned FAISS files.
- Missing model/package => clear stderr error + exit 1.

### 4) Regulation MCP server (`servers/regulation.py`)

FastMCP stdio server, runnable as `python -m servers.regulation`.

Tool:
- `search_rules(query: str, top_k: int = 5) -> list[dict]`
  - NFC-normalize query.
  - Load/reload corpus when `corpus_version` changes (FAISS + BM25 in memory).
  - Retrieve BM25 + FAISS candidates (`N_CANDIDATES=20`), fuse via RRF.
  - Rerank fused candidates with `CrossEncoder(settings.rerank_model)` (manual ML dep), then take top `top_k` **after rerank** as `rag_top5`.
  - Log `rag_top5` via `log_event` (including items below threshold, with `kept=false`) with fields `chunk_id`, `rerank`, `kept`, `bm25_rank`, `dense_rank`.
  - Return only kept items from that reranked top-5 where `rerank >= settings.rag_min_score` (default 0.7). If none kept: `ToolError("NO_RESULT: không có điều khoản đủ liên quan")`.
  - Return list of dicts: `source, van_ban, dieu, khoan, chunk_id, text, score`.

Rules:
- No `print()` to stdout. Use `logs.tool_log` / `log_event`.
- Read-only. No writes to `data/rag`.
- Missing index/corpus/model => controlled `ToolError`/clear failure (no raw traceback as tool result).
- Default `SERVICE_NAME=regulation-mcp` when run as module.

### 5) Benchmark scaffolds (manual evidence)

- `scripts/measure_wer.py --data-dir <path> --model vinai/PhoWhisper-small [--split ...] [--limit ...]`
  - Loads local dataset/audio+transcript manifest; computes WER/CER with `jiwer`.
  - Missing dataset/model/package => clear error, exit 1.
- `scripts/compare_ocr.py --images-dir <path> --pipeline A|B --adapter <config-or-command> --out <jsonl>`
  - Adapter interface for both pipelines; writes one JSON object per image (`image`, `pipeline`, `extracted`, `error`).
  - A default recipe documented: OCR text -> LLM JSON structuring via configured OpenAI-compatible endpoint. B: VLM adapter.
  - No model download/bundled OCR engine.
- `scripts/check_rag.py --questions eval/regulation_questions.phase1.jsonl --out data/rag_eval_phase1.json`
  - Runs 20 questions through local search path (or MCP client mode) and records top5/kept scores for human review.
- `notebooks/asr_ocr_compare.md` (lightweight runbook/checklist) or `.py` scaffold documenting commands and result table template.
- `eval/regulation_questions.phase1.jsonl` — 20 synthetic questions (includes NĐ 123/70 coverage + >=2 out-of-scope questions for NO_RESULT/threshold review).

## File layout (Phase 1 additions)

```text
core/
  schemas.py
  rag.py
servers/
  regulation.py
ingest.py
scripts/
  measure_wer.py
  compare_ocr.py
  check_rag.py
notebooks/
  asr_ocr_compare.md
eval/
  regulation_questions.phase1.jsonl
tests/
  test_schemas.py
  test_rag.py
  test_ingest.py
  test_regulation_search.py
tests/fixtures/regulations/
  sample_rule.txt   (small synthetic fixture for tests)
```

Existing Phase 0 files remain; no unrelated refactors.

## Dependencies / constraints

- Existing pins remain (Phase 0). Phase 1 adds only: `greenlet==3.5.6`, `rank-bm25==0.2.2`, `jiwer==4.0.0`, `pypdf==7.3.1`, `python-docx==1.2.0`.
- `sentence-transformers`/torch are manual prerequisites for real model runs (not default pinned).
- Known env fact: `SQLRecordManager` import currently fails in this venv until `greenlet` is installed (confirmed). Phase 1 must fix this.
- `langchain-community` deprecation warnings are acceptable (already pinned).
- MCP stdio: no stdout, session kept open, FastMCP `mcp.run()`.
- Windows/Python 3.11/one venv only.

## Error handling

- `ingest.py`: missing file/unsupported format/missing model deps => stderr + exit 1.
- `search_rules`: missing index/model load failure/out-of-scope => controlled `ToolError` (`NO_INDEX` / `NO_RESULT` / specific code), logged.
- Benchmark scripts: missing dataset/model/adapter => clear error + exit 1.

## Testing / acceptance

Automated (pytest, no real model download/network required):
- `test_schemas.py`: schema validation/serialization/defaults.
- `test_rag.py`: NFC normalization, stable chunk IDs, Điều/Khoản split, bigram tokenizer, RRF ordering.
- `test_ingest.py`: indexing a small fixture corpus creates FAISS dir + records DB + `corpus_version`; re-ingesting same file yields `num_skipped == chunks` and `num_added == 0` (embedding mocked).
- `test_regulation_search.py`: with fixture index/mocked reranker, `search_rules` returns schema-correct top-k and logs `rag_top5`; below-threshold/out-of-scope gives `NO_RESULT`.

Manual evidence (code-first):
- Place NĐ 123/70 texts locally under `data/regulations/` and run ingest.
- Run `scripts/check_rag.py` over 20 questions; human review marks top-5 reasonable (record artifact).
- Run WER/OCR scripts on local MC-OCR/VIVOS/FOSD subsets; record comparison table.

Phase 1 done when (mapped):
- ASR/OCR comparison scaffold exists and runs against provided local dataset path.
- 20 regulation questions runnable through `search_rules`; top-5 reviewed as reasonable (evidence recorded).
- Re-ingest same document gives `num_skipped` equal to chunk count (automated test + manual run evidence).

## Risks / follow-ups

- Legal source files (NĐ 123/NĐ 70) require manual placement; repo keeps only small synthetic fixtures/questions.
- Embedding/reranker/model downloads are manual/slow on first real run.
- `split_dieu_khoan` heuristics may miss edge formatting; fixture tests cover representative cases.
- Greenlet/SQLRecordManager import issue must be fixed first in implementation.
- Phase 2 adds `core/accounting_rules.py`, speech/invoice/ledger servers, graph, DB.
