# Phase 1 — Thành phần rời và RAG (Code-first) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add Phase 1 code-first deliverables: Pydantic schemas, pure-Python RAG utilities, an idempotent ingest CLI, a stdio `regulation-mcp` server exposing `search_rules`, and manual-evidence benchmark/RAG-check scaffolds with automated tests.

**Architecture:** Keep `core/` pure and deterministic (schemas + RAG parsing/tokenization/fusion). Put side effects in `ingest.py` (FAISS/record-manager writes) and `servers/regulation.py` (MCP tool, in-memory corpus load/rerank). Keep benchmark scripts as thin CLIs that fail clearly when datasets/models/adapters are missing; tests mock embeddings/rerankers so no model download is required.

**Tech Stack:** Python 3.11, pytest, Pydantic v2, FastMCP (`mcp==1.30.0`), `langchain-classic` `SQLRecordManager`/`index`, `langchain-community` FAISS/BM25Retriever, `rank-bm25`, `jiwer`, `pypdf`, `python-docx`, SQLite/FAISS local files.

**Spec:** `docs/superpowers/specs/2026-12-09-phase1-standalone-rag-design.md`

## Global Constraints

- Windows, Python 3.11, one `.venv`; no Docker, no WSL.
- Pinned dependencies use `==` only. Base pins follow proposal section 6; Phase 1 adds only: `greenlet==3.5.6`, `rank-bm25==0.2.2`, `jiwer==4.0.0`, `pypdf==7.3.1`, `python-docx==1.2.0` (unless a verified incompatibility requires a recorded pin adjustment).
- MCP servers use `FastMCP` from `mcp==1.30.0` (`from mcp.server.fastmcp import FastMCP`, `from mcp.server.fastmcp.exceptions import ToolError`). No `print()` to stdout in MCP stdio servers.
- `core/` is pure Python (no MCP, no model loading, no FAISS index I/O). `agent/` and `servers/` do not import each other. Scripts/MCP servers run as modules from repo root.
- Do not create/commit `.env`, `data/`, `logs/`, or `.venv/`; only `.env.example` may be committed for env templates.
- Phase 1 is code-first: no automatic dataset/model download in tests/normal imports; no fine-tuning. Real embedding/reranker/model runs are manual and may require extra install of `sentence-transformers`/torch (not default pinned).
- Phase 1 excludes `core/accounting_rules.py`, speech/invoice/ledger servers, LangGraph graph/router/state, DB schema/migrations, FastAPI, Streamlit, Langfuse wiring.
- `search_rules` must normalize NFC, retrieve BM25+FAISS candidates (`N_CANDIDATES=20`), fuse by RRF, rerank, log `rag_top5` (top-k after rerank, including below-threshold with `kept=false`), and return only kept items where `rerank >= settings.rag_min_score` (default 0.7) else `ToolError("NO_RESULT: ...")`.
- Workspace has no git repo; commit steps are N/A. Do not initialize git.

## File Structure

- Create: `core/schemas.py` — Pydantic domain models (`InvoiceLine`, `Invoice`, `CheckResult`, `Entry`).
- Create: `core/rag.py` — pure RAG helpers (`normalize_text`, `build_chunk_id`, `split_dieu_khoan`, `tokenize_vi`, `rrf`).
- Create: `ingest.py` — CLI entrypoint for regulation ingestion (read/parse/index/save/corpus_version).
- Create: `servers/regulation.py` — FastMCP stdio server with `search_rules`.
- Create: `scripts/measure_wer.py` — ASR WER/CER CLI scaffold (manual data/model).
- Create: `scripts/compare_ocr.py` — OCR pipeline A/B adapter CLI scaffold.
- Create: `scripts/check_rag.py` — 20-question RAG check runner.
- Create: `eval/regulation_questions.phase1.jsonl` — 20 synthetic regulation questions.
- Create: `notebooks/asr_ocr_compare.md` — manual runbook/result template.
- Create: `tests/fixtures/regulations/sample_rule.txt` — tiny synthetic regulation fixture.
- Create: `tests/test_schemas.py`, `tests/test_rag.py`, `tests/test_ingest.py`, `tests/test_regulation_search.py`, `tests/test_phase1_scripts.py`.
- Modify: `requirements.txt` — add 5 pinned Phase 1 deps.

## Review Focus

- `search_rules` on a corpus with no kept hit must raise controlled `ToolError("NO_RESULT: ...")` (not empty success, not traceback text leak).
- Re-ingesting the same unchanged source must produce `num_skipped == chunks` and `num_added == 0` (idempotency) while preserving `corpus_version`/index artifacts.
- MCP server/script failures must never write non-protocol output to stdout (server) and must give clear stderr/ToolError for missing index/model/adapter/dataset path.
- `split_dieu_khoan` must produce stable `chunk_id`s based on legal structure (`source:dieu:khoan[:suffix]`), not positional counters that shift when an inserted clause changes order.
- Rerank/top-k logging must reflect top results **after rerank** (and include below-threshold items with `kept=false`), not pre-rerank retrieval order.

---

### Task 1: Add Phase 1 dependency pins and verify import/runtime smoke

**Files:**
- Modify: `requirements.txt`
- Test: no new pytest file (verification commands)

- [ ] **Step 1: Confirm the known blocker**

Run: `.\.venv\Scripts\python -c "from langchain_classic.indexes import SQLRecordManager, index; print('ok')"`
Expected: FAIL with `ModuleNotFoundError: No module named 'greenlet'` (current known state).

- [ ] **Step 2: Add pinned deps to `requirements.txt`**

Append exactly these lines (keep existing pins unchanged):

```text
greenlet==3.5.6
rank-bm25==0.2.2
jiwer==4.0.0
pypdf==7.3.1
python-docx==1.2.0
```

- [ ] **Step 3: Install and verify**

Run:
`.\.venv\Scripts\python -m pip install -r requirements.txt`
`.\.venv\Scripts\python -m pip check`
`.\.venv\Scripts\python -c "from langchain_classic.indexes import SQLRecordManager, index; from rank_bm25 import BM25Okapi; import jiwer, pypdf, docx, greenlet; print('ok')"`
Expected: install succeeds, `No broken requirements found.`, and import smoke prints `ok`.

- [ ] **Step 4: Record evidence**

Note exact versions/command outputs in task report. If any pin conflicts, stop and record the conflict (do not loosen unrelated pins).

- [ ] **Step 5: Commit**

N/A (no git repo).

### Task 2: Core Pydantic schemas

**Files:**
- Create: `core/schemas.py`
- Test: `tests/test_schemas.py`

**Interfaces:**
- Produces: `InvoiceLine`, `Invoice`, `CheckResult`, `Entry` Pydantic models importable from `core.schemas`.

- [ ] **Step 1: Write the failing test**

```python
from core.schemas import CheckResult, Entry, Invoice, InvoiceLine


def test_invoice_schema_defaults_and_roundtrip():
    invoice = Invoice(
        seller_name="Cong ty A",
        seller_tax_id="0101234567",
        invoice_number="INV-001",
        invoice_date="2026-01-15",
        subtotal=100000,
        vat_amount=10000,
        total_amount=110000,
        lines=[InvoiceLine(description="Hang hoa", quantity=1, unit_price=100000, amount=100000, vat_rate=0.1)],
    )
    data = invoice.model_dump()
    assert data["currency"] == "VND"
    assert data["lines"][0]["description"] == "Hang hoa"
    assert Invoice.model_validate(data).total_amount == 110000


def test_check_result_and_entry_shapes():
    check = CheckResult(code="TOTAL_MATCH", failed=False, severity="review", detail=None)
    entry = Entry(category="dien", amount=110000, vat_amount=10000, entry_date="2026-01-15", vendor="Cong ty A")
    assert check.severity == "review"
    assert entry.version == 1
    assert entry.idempotency_key is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python -m pytest tests/test_schemas.py -v`
Expected: FAIL because `core.schemas` does not exist.

- [ ] **Step 3: Write minimal implementation**

Create `core/schemas.py` with Pydantic v2 `BaseModel` classes and fields from spec (money as `int`, dates as ISO strings, confidence defaults, `extra` not required). Keep pure data models only.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python -m pytest tests/test_schemas.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

N/A (no git repo).

### Task 3: Pure RAG utilities

**Files:**
- Create: `core/rag.py`
- Test: `tests/test_rag.py`

**Interfaces:**
- Produces: `normalize_text(text: str) -> str`, `build_chunk_id(source: str, dieu: str | int, khoan: str | int, suffix: str | None = None) -> str`, `split_dieu_khoan(text: str, *, source: str, van_ban: str, max_chars: int) -> list[dict]`, `tokenize_vi(text: str) -> list[str]`, `rrf(*ranked_lists: list[dict], c: int = 60) -> list[dict]`.

- [ ] **Step 1: Write the failing test**

```python
from core.rag import build_chunk_id, normalize_text, rrf, split_dieu_khoan, tokenize_vi


def test_normalize_and_tokenize_vi():
    assert normalize_text("ho\u0301a \u0111\u01a1n") == "hóa đơn"
    toks = tokenize_vi("Hóa đơn GTGT")
    assert "hóa" in toks
    assert "hóa_đơn" in toks


def test_build_chunk_id_is_stable():
    assert build_chunk_id("ND70_2025", 4, 2) == "ND70_2025:4:2"
    assert build_chunk_id("ND70_2025", 4, 2, "a") == "ND70_2025:4:2:a"


def test_split_dieu_khoan_produces_structured_chunks():
    text = """
Điều 1. Phạm vi
Khoản 1. Quy định chung về hóa đơn.
Khoản 2. Áp dụng cho doanh nghiệp.
Điều 2. Nguyên tắc
Khoản 1. Hóa đơn phải hợp pháp.
""".strip()
    chunks = split_dieu_khoan(text, source="ND_TEST", van_ban="Nghị định TEST", max_chars=500)
    assert [c["chunk_id"] for c in chunks] == ["ND_TEST:1:1", "ND_TEST:1:2", "ND_TEST:2:1"]
    assert chunks[0]["dieu"] == "1"
    assert chunks[0]["ten_dieu"] == "Phạm vi"
    assert chunks[0]["khoan"] == "1"
    assert "Nghị định TEST, Điều 1 (Phạm vi), Khoản 1:" in chunks[0]["text"]


def test_rrf_fuses_by_chunk_id():
    a = [{"chunk_id": "x", "text": "X"}, {"chunk_id": "y", "text": "Y"}]
    b = [{"chunk_id": "y", "text": "Y"}, {"chunk_id": "x", "text": "X"}]
    fused = rrf(a, b)
    assert {item["chunk_id"] for item in fused} == {"x", "y"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python -m pytest tests/test_rag.py -v`
Expected: FAIL because `core.rag` does not exist.

- [ ] **Step 3: Write minimal implementation**

Implement pure functions. Parsing approach: normalize NFC, detect `Điều <n>. <name>` and `Khoản <n>. <text>` with regex; accumulate current Điều; emit one chunk per Khoản; split long Khoản by point markers (`a)`, `b)`, ...) then sentence boundaries when above `max_chars`, adding suffixes `a/b/c` to `chunk_id`. Do not use positional counters. Keep deterministic.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python -m pytest tests/test_rag.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

N/A (no git repo).

### Task 4: Idempotent ingest CLI

**Files:**
- Create: `ingest.py`
- Create: `tests/fixtures/regulations/sample_rule.txt`
- Test: `tests/test_ingest.py`

**Interfaces:**
- Consumes: `core.rag.split_dieu_khoan`, `config.settings`.
- Produces: CLI `python ingest.py <path>` printing one JSON summary line/object; creates/updates `data/rag/<model-slug>/index.faiss|index.pkl`, `data/rag/records.db`, `data/rag/<model-slug>/corpus_version`.

- [ ] **Step 1: Write the failing test**

```python
import json
import subprocess
import sys
from pathlib import Path


class FakeEmbeddings:
    def embed_documents(self, texts):
        return [[float((sum(map(ord, t)) + i) % 7), 1.0, 0.5, 0.0] for i, t in enumerate(texts)]

    def embed_query(self, text):
        return [float(sum(map(ord, text)) % 7), 1.0, 0.5, 0.0]


def test_ingest_same_file_twice_is_idempotent(tmp_path, monkeypatch):
    repo = Path(__file__).resolve().parents[1]
    source = tmp_path / "ND_TEST.txt"
    source.write_text(
        "Điều 1. Phạm vi\nKhoản 1. Quy định chung về hóa đơn điện tử.\nKhoản 2. Áp dụng cho hộ kinh doanh.\n",
        encoding="utf-8",
    )
    rag_dir = tmp_path / "rag"
    monkeypatch.setenv("VECTOR_STORE_DIR", str(rag_dir))
    monkeypatch.setenv("EMBED_MODEL", "fake-embed")

    # run ingest in-process with monkeypatched embeddings factory
    import ingest

    monkeypatch.setattr(ingest, "build_embeddings", lambda model_name: FakeEmbeddings())
    first = ingest.ingest_file(str(source))
    second = ingest.ingest_file(str(source))

    assert first["num_added"] == 2
    assert first["num_skipped"] == 0
    assert second["num_added"] == 0
    assert second["num_skipped"] == 2
    assert (rag_dir / "fake_embed" / "corpus_version").exists()
```

(Implement `build_embeddings` seam in `ingest.py` so tests can monkeypatch without downloading models. Use the same slug rule in test path assertion as production: lowercase non-word -> `_`.)

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python -m pytest tests/test_ingest.py -v`
Expected: FAIL because `ingest` module/functions do not exist.

- [ ] **Step 3: Write minimal implementation**

In `ingest.py` implement:
- `read_source_text(path: Path) -> str` (`.txt/.md` utf-8; `.pdf` via `pypdf`; `.docx` via `python-docx`; else clear error).
- `derive_source_and_van_ban(path: Path, text: str) -> tuple[str, str]`.
- `build_embeddings(model_name: str)` (returns `HuggingFaceEmbeddings` in production).
- `ingest_file(path: str) -> dict` (normalize, split, FAISS/SQLRecordManager/index/save/bump corpus_version).
- `main(argv=None)` CLI parsing + JSON print + exit code.

Keep stdout to final JSON only. Use local FAISS deserialization only for project-owned path.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python -m pytest tests/test_ingest.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

N/A (no git repo).

### Task 5: Regulation MCP server (`search_rules`)

**Files:**
- Create: `servers/regulation.py`
- Test: `tests/test_regulation_search.py`

**Interfaces:**
- Consumes: `core.rag.normalize_text`, `core.rag.rrf`, `core.rag.tokenize_vi`, `config.settings`, `logs.tool_log/log_event`.
- Produces: FastMCP stdio server module `servers.regulation` with tool `search_rules(query: str, top_k: int = 5) -> list[dict]`.

- [ ] **Step 1: Write the failing test**

```python
import json
import os
import subprocess
import sys
from pathlib import Path


def test_regulation_search_returns_top5_and_logs(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo) + os.pathsep + env.get("PYTHONPATH", "")
    env["LOG_DIR"] = str(tmp_path / "logs")
    # Test harness uses a tiny local fixture index + fake reranker via env/config hook.
    env["REGULATION_TEST_MODE"] = "1"
    env["VECTOR_STORE_DIR"] = str(tmp_path / "rag")

    proc = subprocess.run(
        [sys.executable, "-m", "scripts.regulation_smoke_client"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert len(payload["results"]) >= 1
    assert {"source", "van_ban", "dieu", "khoan", "chunk_id", "text", "score"}.issubset(payload["results"][0].keys())

    log = tmp_path / "logs" / "regulation-mcp.jsonl"
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert any(e["event"] == "rag_top5" for e in events)
```

(If implementing this exact smoke client is too heavy, replace with an in-process async test that calls `search_rules` function against a fake corpus/monkeypatched reranker and asserts `ToolError("NO_RESULT")` for out-of-scope query; keep the same assertions about shape and rag_top5 logging.)

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python -m pytest tests/test_regulation_search.py -v`
Expected: FAIL because server/tool/test harness does not exist.

- [ ] **Step 3: Write minimal implementation**

Implement `servers/regulation.py`:
- `FastMCP("regulation")`, `SERVICE_NAME` default `regulation-mcp`.
- `Corpus` loader that reloads FAISS/BM25 when `corpus_version` changes.
- `search_rules` tool: normalize query, retrieve (`bm25` + FAISS), RRF, rerank, sort/take top_k after rerank, log `rag_top5` (including below-threshold), filter by `rag_min_score`, return kept dicts or raise `ToolError("NO_RESULT: ...")`.
- Provide a narrow test seam (e.g. `REGULATION_TEST_MODE=1` uses fixture docs/fake reranker) so pytest needs no real models.

No stdout prints.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python -m pytest tests/test_regulation_search.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

N/A (no git repo).

### Task 6: Benchmark/check scaffolds and question set

**Files:**
- Create: `scripts/measure_wer.py`
- Create: `scripts/compare_ocr.py`
- Create: `scripts/check_rag.py`
- Create: `eval/regulation_questions.phase1.jsonl`
- Create: `notebooks/asr_ocr_compare.md`
- Test: `tests/test_phase1_scripts.py`

**Interfaces:**
- Produces runnable CLIs with clear `--help` and missing-input errors; 20-question JSONL file.

- [ ] **Step 1: Write the failing test**

```python
import json
import subprocess
import sys
from pathlib import Path


def test_phase1_question_set_has_20_questions():
    repo = Path(__file__).resolve().parents[1]
    rows = [json.loads(line) for line in (repo / "eval/regulation_questions.phase1.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 20
    assert sum(1 for r in rows if r.get("out_of_scope")) >= 2
    assert all("question" in r for r in rows)


def test_measure_wer_missing_data_fails_clearly():
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run([sys.executable, "scripts/measure_wer.py", "--data-dir", "Z:/missing"], cwd=repo, capture_output=True, text=True)
    assert proc.returncode != 0
    assert "missing" in (proc.stderr + proc.stdout).lower()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python -m pytest tests/test_phase1_scripts.py -v`
Expected: FAIL because files/scripts do not exist.

- [ ] **Step 3: Write minimal implementation**

Create CLIs with argparse:
- `measure_wer.py`: args `--data-dir --model --split --limit --out`; validate dataset path exists; load model/transcribe only in runtime path; compute WER/CER via `jiwer` when inputs available.
- `compare_ocr.py`: args `--images-dir --pipeline {A,B} --adapter --out --limit`; iterate local images; adapter interface as command template/config; emit JSONL; no bundled OCR/VLM.
- `check_rag.py`: args `--questions --out --mode {direct,mcp}`; load questions and run against `search_rules`/MCP client as configured.

Create `eval/regulation_questions.phase1.jsonl` with 20 synthetic Vietnamese questions about NĐ 123/70 and 2+ out-of-scope. Create `notebooks/asr_ocr_compare.md` runbook with commands and a markdown result table template.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python -m pytest tests/test_phase1_scripts.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

N/A (no git repo).

### Task 7: Verification and handoff evidence

**Files:**
- Modify: none (unless a defect is found)
- Test: existing suites

- [ ] **Step 1: Run focused Phase 1 tests**

Run: `.\.venv\Scripts\python -m pytest tests/test_schemas.py tests/test_rag.py tests/test_ingest.py tests/test_regulation_search.py tests/test_phase1_scripts.py -v`
Expected: PASS.

- [ ] **Step 2: Run full pytest and pip check**

Run:
`.\.venv\Scripts\python -m pytest -q`
`.\.venv\Scripts\python -m pip check`
Expected: all tests pass; `No broken requirements found.`

- [ ] **Step 3: Smoke-check module entrypoints (no model download)**

Run:
`.\.venv\Scripts\python -m scripts.compare_ocr --help`
`.\.venv\Scripts\python -m scripts.measure_wer --help`
`.\.venv\Scripts\python -m scripts.check_rag --help`
Expected: help exits 0. (If scripts are not package modules, run `python scripts/<name>.py --help` instead; use the form that matches implementation.)

- [ ] **Step 4: Record manual-evidence TODOs (code-first)**

Record in handoff/report:
- Place NĐ 123/70 source files locally in `data/regulations/` and run `python ingest.py ...`.
- Run `python scripts/check_rag.py ...` over 20 questions and manually review top-5 relevance.
- Run ASR/OCR scripts on local MC-OCR/VIVOS/FOSD subsets and record WER/comparison table.
- Install `sentence-transformers`/torch manually before real model runs.

- [ ] **Step 5: Final review handoff**

Collect evidence paths/command outputs. Do not start Phase 2.

## Notes for Implementers

- `langchain-community` APIs emit deprecation warnings; do not treat warnings as failure unless tests fail.
- Prefer fake embedding objects in tests (`embed_documents`/`embed_query`) to avoid model downloads.
- When using FAISS `load_local`, only load project-owned local paths.
- If `index()` or record manager API differs in pinned versions, adapt minimally and document the delta in report; keep tests and spec behavior intact.
