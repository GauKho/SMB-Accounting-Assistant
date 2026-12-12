# Phase 0 — Dựng nền (Foundation) Design Spec

> Status: approved direction (2026-12-09, "duyệt" + "2A" for LLM gate). Updated to match proposal revision 2026-12-09 8:21 PM (1868 lines). This document defines what Phase 0 builds and how to verify it. It does not start Phase 1+ feature work.

## 1. Context

This is the first implementation phase of the project described in `Proposal Trợ lý kế toán SMB bằng giọng nói + ảnh hóa đơn.md` (latest revision 2026-12-09, 1868 lines). The proposal defines a 4-week MVP for a Vietnamese SMB accounting agent (voice + invoice image + NLP) built with LangChain/LangGraph and four MCP stdio servers.

Phase 0 exists to de-risk the foundation before any domain feature work: pinned Python environment, project config skeleton, structured JSON logging, OpenAI-compatible LLM connectivity, and a working MCP stdio session-kept-open tool call. Proposal section 9 places Phase 0 as a 2–3 day phase whose risks are installation and wiring, not business logic.

The proposal's current technology choice (section 6 / A.14 / appendix B) uses **SQLite** for ledger/checkpoints, **FAISS + LocalJSONRecordManager (SQLite)** for RAG, and local/Supabase file storage — no PostgreSQL, no pgvector, no Docker, no WSL. Phase 0 must align with this.

## 2. Goals

Phase 0 is done only when all of the following are true:

- A Python 3.11 virtual environment installs from a pinned `requirements.txt` without unresolved dependency conflicts.
- `config.py` and `.env.example` exist per proposal A.14, providing the configuration skeleton (`pydantic-settings`, reads `.env`) used by later phases.
- `logs.py` exists as the real shared JSON logger (proposal A.13 shape) and emits structured stderr/JSONL events.
- `scripts/check_llm.py` passes two checks against the configured OpenAI-compatible endpoint: tool calling and structured output. It also prints the real model name returned by the endpoint. (Decision 2A: this is a real gate when credentials are available; the user/builder runs it with real `.env` values and records the result.)
- A minimal MCP server over stdio can be started by a client, kept open as a session, and used to call one tool successfully. The resulting logs contain `tool_call` (client-side interceptor) and `tool_end` (server-side tool log).

## 3. Non-goals

Phase 0 does **not** build:

- The 4 product MCP servers (`speech`, `invoice`, `ledger`, `regulation`) beyond a throwaway smoke probe.
- LangGraph graph, agent state, review gate, prompts, DB schema/migrations, RAG index, OCR/ASR, FastAPI, or Streamlit.
- Real SQLite ledger/checkpoint schema or FAISS ingestion (Phase 1+). `config.py` only defines settings; it does not create/migrate data.
- Langfuse tracing setup beyond a minimal local `redact_pii` function required by `logs.py` (full observability is Phase 3).
- Docker/WSL packaging, deployment, or CI.
- Real accounting/business rules.

## 4. Constraints (from proposal, binding)

- OS/dev target: Windows, Python 3.11, one venv. No Docker, no WSL.
- MCP transport: stdio. Backend/client keeps the MCP session open for the process lifetime; do not open a new session per tool call.
- Pinned versions from proposal section 6 (all `==`): `langchain==1.5.3`, `langchain-core==1.9.2`, `langgraph==1.3.0`, `langchain-mcp-adapters==0.3.2`, `mcp==1.30.0`, `langgraph-checkpoint-sqlite==3.1.3`, `langchain-community==0.4.2`, `faiss-cpu==1.16.1`, `pydantic-settings==2.16.4`; `supabase==2.34.1` only when `FILE_STORE=supabase`.
- Use `FastMCP` from `mcp==1.30.0` for MCP servers (`langchain-mcp-adapters` 0.3.2 requires `mcp<2`).
- Repo structure and conventions follow proposal 9.1/9.2. `core/` is pure Python; `agent/` and `servers/` do not import each other. MCP servers are run as modules (`python -m ...`) from repo root.
- No `print()` to stdout in MCP stdio servers; logs go to stderr + `logs/<service>.jsonl`.
- Secrets/config live in `.env` (gitignored); commit only `.env.example`.
- Proposal pseudo-code is a design sketch; real API names must be verified against the pinned package versions when implemented.

## 5. Approaches considered

### Approach A (chosen): real foundation slice, smoke-only product surface

Create the actual Phase 0 foundation modules in their final locations (`config.py`, `logs.py`, `core/errors.py`, minimal `observability.py`, `agent/mcp_client.py` session/logging skeleton) and prove them with a throwaway `scripts/smoke_mcp_server.py` plus a smoke client script. The smoke exercises the real stdio session-kept-open pattern and real logging interceptor.

Why chosen: it satisfies the Phase 0 acceptance exactly, produces reusable code that Phase 1 extends, and keeps throwaway code out of `servers/` (which 9.1 reserves for the 4 product servers).

### Approach B: throwaway smoke-only script with no reusable modules

Write one standalone script that starts an MCP server and calls it directly with ad-hoc logging.

Why not: passes a narrow demo but creates rework. It would not establish `config.py`, `logs.py`/A.13, `core/errors.py`, or the `agent/mcp_client.py` pattern that Phase 1 depends on.

### Approach C: scaffold one real product server in Phase 0

Implement `servers/regulation.py` or another real server with a temporary ping tool.

Why not: pollutes a product server with throwaway behavior and couples Phase 0 to Phase 1 domain choices.

## 6. Approved design decisions

1. **Follow proposal section 6 pins, plus minimal direct pins needed by Phase 0.** Base `requirements.txt` on the proposal's pinned list. Add `langchain-openai==1.8.8` (required for `ChatOpenAI` / OpenAI-compatible endpoint used by `check_llm.py`; compatibility verified on 2026-12-09 by installing the full pinned set in a clean Python 3.11 venv, `pip check` passed). Add direct tools used by Phase 0: `python-dotenv==1.2.4`, `pytest==9.2.0`, `pytest-asyncio==1.5.0`. `pydantic` is pinned explicitly as `pydantic==2.14.4` (compatible with `pydantic-settings==2.16.4`). `supabase==2.34.1` is included but only required at runtime when `FILE_STORE=supabase` (default is local); the plan must confirm install works on Windows.
2. **Make `logs.py` real, with minimal dependencies.** Implement `logs.py` per A.13. Because A.13 imports `observability.redact_pii` and `core.errors.DomainError`, Phase 0 also creates `core/errors.py` and a minimal `observability.py` containing `redact_pii` only (no Langfuse client setup yet). This avoids a throwaway logger rewrite.
3. **Smoke MCP is a probe, not a product server.** The minimal MCP server lives at `scripts/smoke_mcp_server.py` (throwaway probe). The smoke client uses the real `agent/mcp_client.py` session-kept-open + `log_tool_calls` wiring. No file under `servers/` is required in Phase 0 except an empty package marker if needed later; product servers start in Phase 1.
4. **Phase 0 config is the A.14 skeleton, not full runtime wiring.** Create `config.py` and `.env.example` following A.14 so later phases extend a single settings source. Phase 0 does not instantiate DB connections, load FAISS, or require Supabase credentials; config only needs to load/validate the fields required for Phase 0 checks.
5. **LLM gate is real (2A).** P0-LLM-1/2 are hard pass gates when credentials are available. The builder implements `scripts/check_llm.py` so it fails clearly on missing config or unsupported endpoint features; the user/builder runs it with real `OPENAI_BASE_URL`/`OPENAI_API_KEY`/`OPENAI_MODEL` and records the returned model name.

## 7. Design

### 7.1 Repository / file layout (Phase 0 subset)

Create only the files needed for Phase 0, placed where proposal 9.1 expects them:

```text
<repo-root>/
├── .env.example
├── .gitignore
├── requirements.txt
├── config.py
├── logs.py
├── observability.py
├── agent/
│   ├── __init__.py
│   └── mcp_client.py
├── core/
│   ├── __init__.py
│   └── errors.py
├── scripts/
│   ├── check_llm.py
│   ├── smoke_mcp_server.py
│   └── smoke_mcp_client.py
├── tests/
│   ├── test_logs.py
│   ├── test_errors.py
│   └── test_mcp_smoke.py             (optional; see verification)
├── data/                              (gitignored, created as needed)
└── logs/                              (gitignored, created at runtime)
```

Notes:
- `servers/` is intentionally not created in Phase 0 (Phase 1 adds it). A package marker may be added later only if needed.
- Existing proposal files in the workspace remain untouched.
- Do not commit `.env`, `data/`, `logs/`, or venv.

### 7.2 Environment and dependencies

`requirements.txt` contains pinned, `==` versions. Phase 0 set (proposal section 6 plus approved Phase 0 additions):

```text
langchain==1.5.3
langchain-core==1.9.2
langgraph==1.3.0
langchain-mcp-adapters==0.3.2
mcp==1.30.0
langgraph-checkpoint-sqlite==3.1.3
langchain-community==0.4.2
faiss-cpu==1.16.1
pydantic-settings==2.16.4
supabase==2.34.1
langchain-openai==1.8.8
pydantic==2.14.4
python-dotenv==1.2.4
pytest==9.2.0
pytest-asyncio==1.5.0
```

Rules:
- Versions are pinned with `==`.
- Adding a dependency requires updating this file and recording the reason (Phase 0 spec or later appendix B note).
- The venv is created with Python 3.11 on Windows.
- If `supabase==2.34.1` cannot be installed in the target Windows/Python 3.11 environment, stop and record the blocker; do not silently drop it because proposal section 6 pins it (runtime use remains optional behind `FILE_STORE=supabase`).

`.env.example` follows proposal A.14 names (no secrets). Minimal Phase 0-relevant values are uncommented with safe defaults where appropriate:

```text
# OpenAI-compatible endpoint (required for P0-LLM-1/2)
OPENAI_BASE_URL=
OPENAI_API_KEY=
OPENAI_MODEL=

# ASR / OCR
ASR_MODEL=vinai/PhoWhisper-small
OCR_MODE=pipeline

# File store (A.14)
FILE_STORE=local
FILES_DIR=data/files

# SQLite (A.14) - Phase 0 defines config only; no DB schema work in Phase 0
DATABASE_PATH=data/ledger.db
CHECKPOINT_PATH=data/checkpoints.db

# RAG (Phase 1+)
VECTOR_STORE_DIR=data/rag
EMBED_MODEL=BAAI/bge-m3
RERANK_MODEL=BAAI/bge-reranker-v2-m3
RAG_MIN_SCORE=0.7

# Supabase (only when FILE_STORE=supabase)
SUPABASE_URL=
SUPABASE_KEY=
SUPABASE_BUCKET=invoices

# Logging
SERVICE_NAME=agent
LOG_DIR=logs
```

### 7.3 `config.py`

Implement the A.14 settings skeleton using `pydantic-settings`:

- `class Settings(BaseSettings)` with `model_config = SettingsConfigDict(env_file='.env', extra='ignore')`.
- Fields matching A.14: `openai_base_url`, `openai_api_key`, `openai_model`, `asr_model`, `ocr_mode`, `file_store`, `files_dir`, `supabase_url`, `supabase_key`, `supabase_bucket`, `database_path`, `checkpoint_path`, `vector_store_dir`, `embed_model`, `rerank_model`, `rag_min_score`, `log_dir`.
- Convenience properties from A.14: `llm_base_url`, `llm_api_key`, `llm_model` (map to `openai_*` names).
- `settings = Settings()` module-level instance is acceptable only if it does not break imports when `.env` is absent for non-LLM tests; otherwise provide a lazy `get_settings()`/safe default pattern. The implementation plan must pick one and keep it consistent.

Phase 0 does not require the FileStore classes from A.14 to be implemented (they belong with storage/runtime work); config only.

### 7.4 `core/errors.py`

Small, pure-Python domain error type used by later `core/` and by `logs.tool_log` (A.13 / 9.2):

```python
class DomainError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)
```

No MCP/LangChain imports.

### 7.5 `observability.py` (Phase 0 minimal)

Provide only what `logs.py` needs now:

- `redact_pii(data, key=None)` following the A.9/A.13 shape: mask configured PII keys, mask 10/13-digit MST and +84 phone patterns in strings, recurse dict/list, leave other values unchanged.
- No Langfuse client initialization in Phase 0 (no network side effects on import). Phase 3 expands this file.

This keeps `logs.py` aligned with A.13 while avoiding a Phase 3 dependency.

### 7.6 `logs.py`

Implement the A.13 design with Phase 0-safe behavior:

- Configure `logging` logger named `progress`, no propagation, INFO level.
- Handlers: stderr `StreamHandler` and `FileHandler` to `logs/<SERVICE>.jsonl` (UTF-8). Creating `logs/` at import/runtime is acceptable.
- `SERVICE` from `SERVICE_NAME` env var, default `agent`.
- Context vars: `turn_id_var`, `thread_id_var` (default empty string).
- `log_event(event, **fields)` emits one JSON line with `ts`, `service`, `turn_id`, `thread_id`, `event`, then redacted fields. Use `json.dumps(..., ensure_ascii=False, default=str)`.
- `ms_since(t0)` helper.
- `tool_log(tool, **args)` context manager: log `tool_start`; on `DomainError` log `tool_error` and raise `ToolError(f"{e.code}: {e}")`; on other exceptions log `tool_error` and re-raise; on success log `tool_end`.
- `log_tool_calls(request, handler)` async interceptor (A.13/A.3 shape): time the call, log `tool_call` with `server=request.server_name`, `tool=request.name`, `ms`, and `error` on failure; re-raise on failure.

Windows/stdio rule: never write to stdout.

### 7.7 `agent/mcp_client.py` (Phase 0 skeleton)

Implement the real MCP client pattern from A.3, scoped to what Phase 0 needs:

- Define `SERVER_ENV` / connection builder shape compatible with A.3. For Phase 0 smoke, expose a way to point at the smoke server command (`python -m scripts.smoke_mcp_server` or equivalent absolute command/args) and env (`SERVICE_NAME=smoke-mcp`).
- Use `MultiServerMCPClient` and `client.session(name)` as an async context manager (session kept open).
- Use `load_mcp_tools(session, server_name=name, handle_tool_errors=False, tool_interceptors=[log_tool_calls])`.
- Manage lifecycle with `AsyncExitStack` so sessions close cleanly.
- Provide a small async `run_smoke()`/CLI entry path (or let `scripts/smoke_mcp_client.py` call the module) that:
  1. opens the smoke session;
  2. loads tools;
  3. invokes the smoke tool once;
  4. prints the tool result to stderr or returns it (no stdout protocol pollution from server side; client script stdout is acceptable if it does not host an MCP server).

Do not implement full Phase 1 graph routing, `Result`/`KNOWN_CODES`/`RETRYABLE` mapping, or all 4 product servers. Leave clear extension points matching A.3 names where practical.

### 7.8 MCP smoke server (`scripts/smoke_mcp_server.py`)

A throwaway stdio FastMCP server used only by Phase 0 acceptance:

- Uses `FastMCP` from `mcp.server.fastmcp`.
- Sets `SERVICE_NAME` default appropriate for logs (e.g. `smoke-mcp`) when run as script.
- Exposes one deterministic tool, e.g. `ping(message: str) -> dict` returning `{"ok": true, "echo": message}`.
- Wraps the tool body with `tool_log(...)`.
- No DB, no model loading, no stdout prints.
- Runnable as module from repo root: `python -m scripts.smoke_mcp_server`.

This file may be deleted after Phase 1 if no longer useful; the pattern it proves must remain.

### 7.9 Smoke client (`scripts/smoke_mcp_client.py`)

A small script that proves the acceptance end-to-end:

- Loads `.env` if present (not required for smoke).
- Configures/uses `agent.mcp_client` to start the smoke server over stdio and keep the session open.
- Calls the `ping` tool once with a fixed input.
- Asserts/prints that a result came back.
- Exits non-zero on failure.

Expected observable log events across both processes:
- client-side: `tool_call` (from `log_tool_calls`)
- server-side: `tool_end` (from `tool_log` around `ping`)

### 7.10 LLM endpoint check (`scripts/check_llm.py`)

Purpose: de-risk proposal risk "LLM gọi tool kém hoặc trả JSON sai schema / endpoint tự đổi model" early (proposal section 8).

Behavior:
- Load `.env` (`python-dotenv`).
- Require `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`.
- Use `ChatOpenAI` from `langchain_openai` with configured base URL/key/model.
- **Check 1 — tool calling:** bind a simple tool/schema (e.g. calculator/add or a dummy `get_weather`-style function) and verify the model returns a tool call with expected arguments.
- **Check 2 — structured output:** request a small Pydantic schema (e.g. `IntentProbe {intent: Literal[...], confidence: float}`) and verify parsed/validated output.
- Print the real model name returned by the endpoint (`response_metadata` / model field as available). Fail loudly if missing.
- Exit code 0 only when both checks pass.

Do not send real invoice data. Use synthetic prompts only.

Decision 2A: this script is a real Phase 0 gate. It must be executed with real credentials during Phase 0 verification (by the user/builder in this environment) and the observed model name + pass/fail recorded in completion notes.

## 8. Verification / acceptance checks

All commands run from repo root on Windows (PowerShell shown), unless noted.

| ID | Check | Pass condition |
|---|---|---|
| P0-ENV-1 | `py -3.11 -m venv .venv` (or equivalent) + install | venv created with Python 3.11 |
| P0-ENV-2 | `pip install -r requirements.txt` | installs cleanly; `pip check` reports no broken requirements |
| P0-CFG-1 | `python -c "from config import Settings; print(Settings.model_fields.keys())"` (or equivalent) | config imports and exposes A.14 fields without requiring real secrets/DB/files |
| P0-LOG-1 | `pytest -q tests/test_logs.py tests/test_errors.py` | passes; confirms redaction + event shape + DomainError/ToolError behavior |
| P0-MCP-1 | `python -m scripts.smoke_mcp_client` | exits 0; tool result returned |
| P0-MCP-2 | inspect `logs/agent.jsonl` and `logs/smoke-mcp.jsonl` after smoke | contains a `tool_call` event and a `tool_end` event for the smoke tool |
| P0-LLM-1 | `python scripts/check_llm.py` with valid `.env` | prints endpoint-returned model name; tool-calling check passes |
| P0-LLM-2 | same run | structured-output check passes; process exits 0 |

Evidence for P0-LLM-1/2 (2A): capture the command output including model name in Phase 0 completion notes / handoff message.

## 9. Risks and mitigations

- **MCP adapter API may differ from pseudo-code.** Mitigation: Phase 0 verifies against pinned `langchain-mcp-adapters==0.3.2` / `mcp==1.30.0` (API shape checked during spec: `MultiServerMCPClient.session()` and `load_mcp_tools()` signatures match proposal intent).
- **LLM endpoint may not support tool calling or structured output, or may return a different model than configured.** Mitigation: `check_llm.py` is a hard gate (2A); record model name and failure mode before Phase 1.
- **`supabase==2.34.1` install/runtime footprint on Windows.** Mitigation: it is pinned by proposal; install is verified in P0-ENV-2. Runtime use is guarded by `FILE_STORE=supabase` and no Supabase code is required in Phase 0.
- **`logs.py` import side effects.** Mitigation: file handler creation is limited to `logs/`; no network calls; no stdout.
- **`Settings()` import side effect when `.env` is absent.** Mitigation: config design must allow import/tests without real secrets; plan picks lazy/safe pattern.
- **Windows selector event loop issue (proposal 6).** Not exercised by Phase 0 smoke (no psycopg async). The note remains in proposal; Phase 0 does not add conflicting async DB code.

## 10. Out of scope / left to the builder

- Exact PowerShell ergonomics for venv activation (`Activate.ps1` policy) — document the working command.
- Whether `config.py` uses module-level `settings = Settings()` or a lazy getter, as long as P0-CFG-1 and Phase 0 tests pass cleanly.
- Whether the smoke client is a thin wrapper over `agent.mcp_client` or calls a public `main()` in that module.
- Minor naming inside smoke scripts, as long as acceptance checks and repo conventions are preserved.
- README drafting beyond what is needed to run Phase 0 checks (full README is Phase 5).

## 11. Handoff

After this spec is approved:
1. Builder review was run against the previous revision; the blocking gaps (DB/pgvector ownership, LLM gate) were resolved by the proposal update (SQLite/FAISS, no pgvector in Phase 0) and user decision 2A.
2. Invoke `writing-plans` to produce the Phase 0 implementation plan.
3. Do not start Phase 1 work inside Phase 0 implementation.
