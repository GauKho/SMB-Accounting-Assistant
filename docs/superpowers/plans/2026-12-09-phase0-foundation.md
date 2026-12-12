# Phase 0 Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the Phase 0 foundation (pinned Python 3.11 env, config skeleton, JSON logging, MCP stdio smoke with session kept open, and LLM endpoint check) so Phase 1 can build on verified plumbing.

**Architecture:** Small real foundation modules in final repo locations (`config.py`, `logs.py`, `observability.py`, `core/errors.py`, `agent/mcp_client.py`) plus throwaway smoke scripts under `scripts/`. Verification is TDD for pure modules and command-level smoke for MCP/LLM boundaries.

**Tech Stack:** Python 3.11 (Windows), `langchain==1.5.3`, `langchain-core==1.9.2`, `langgraph==1.3.0`, `langchain-mcp-adapters==0.3.2`, `mcp==1.30.0` (FastMCP stdio), `langchain-openai==1.8.8`, `pydantic-settings==2.16.4`, `pytest==9.2.0`.

**Spec:** `docs/superpowers/specs/2026-12-09-phase0-foundation-design.md`

## Global Constraints

- Windows, Python 3.11, one venv; no Docker, no WSL.
- MCP transport is stdio; keep the MCP session open for process lifetime (never open a new session per tool call).
- Pinned dependencies use `==` only; base pins follow proposal section 6 plus approved Phase 0 additions in the spec.
- MCP servers use `FastMCP` from `mcp==1.30.0` (`from mcp.server.fastmcp import FastMCP`, `from mcp.server.fastmcp.exceptions import ToolError`).
- No `print()` to stdout in MCP stdio servers; logs go to stderr and `logs/<service>.jsonl`.
- `core/` is pure Python; `agent/` and `servers/` do not import each other. Scripts/MCP servers run as modules from repo root (`python -m ...`).
- Do not create/commit `.env`, `data/`, `logs/`, or `.venv/`; commit only `.env.example`.
- Phase 0 does not build the 4 product MCP servers, LangGraph graph, DB schema/migrations, RAG index, OCR/ASR, FastAPI, or Streamlit.
- P0-LLM-1/2 is a real gate (decision 2A): run `scripts/check_llm.py` with real `OPENAI_BASE_URL`/`OPENAI_API_KEY`/`OPENAI_MODEL` and record the returned model name.
- This workspace is not currently a git repo. Commit steps are N/A unless the user initializes git; do not initialize git automatically.

## Review Focus

- `logs.py` / smoke server accidentally writes to stdout, corrupting MCP stdio framing; a person running the smoke expects the tool call to succeed with no stdout noise from the server.
- `config.Settings()` import or construction fails when `.env` is absent because a field has no safe default; a person running tests/smoke without secrets expects imports to work (only `check_llm.py` should fail, with a clear message).
- `python scripts/check_llm.py` with missing env vars crashes with an opaque traceback; a person expects a clear non-zero error naming the missing `OPENAI_*` variables.
- `tool_log` converts `DomainError` to `ToolError` but drops the code from logs/message; a person debugging a failure expects `tool_error` to include `code` and the raised `ToolError` text to contain `CODE: message`.
- The smoke client exits 0 even when the tool result is missing or malformed; a person expects the returned payload to prove the real `ping` tool ran (contains `ok` true and the echoed message).

---

### Task 1: Scaffold environment and pinned dependencies

**Files:**
- Create: `.gitignore`
- Create: `.env.example`
- Create: `requirements.txt`
- Create: `core/__init__.py`
- Create: `agent/__init__.py`
- Create: `scripts/__init__.py`
- Create: `tests/__init__.py`

**Interfaces:**
- Consumes: proposal section 6 pins and A.14 env names.
- Produces: installable repo skeleton; `.env.example` names for `config.py`/`check_llm.py`; packages importable as `core`, `agent`, `scripts`.

- [ ] **Step 1: Create the scaffold files**

Write `.gitignore` containing at least:
```gitignore
.venv/
.env
__pycache__/
*.pyc
.pytest_cache/
data/
logs/
```

Write `.env.example` exactly as the spec's A.14-aligned block (includes `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `FILE_STORE=local`, `FILES_DIR=data/files`, `DATABASE_PATH=data/ledger.db`, `CHECKPOINT_PATH=data/checkpoints.db`, `VECTOR_STORE_DIR=data/rag`, `EMBED_MODEL=BAAI/bge-m3`, `RERANK_MODEL=BAAI/bge-reranker-v2-m3`, `RAG_MIN_SCORE=0.7`, `SUPABASE_URL=`, `SUPABASE_KEY=`, `SUPABASE_BUCKET=invoices`, `SERVICE_NAME=agent`, `LOG_DIR=logs`).

Write `requirements.txt` with the exact pinned lines from the spec (proposal section 6 pins + `langchain-openai==1.8.8`, `pydantic==2.14.4`, `python-dotenv==1.2.4`, `pytest==9.2.0`, `pytest-asyncio==1.5.0`).

Create empty `core/__init__.py`, `agent/__init__.py`, `scripts/__init__.py`, `tests/__init__.py`.

- [ ] **Step 2: Create the venv and install**

Run:
```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\python -m pip install -r requirements.txt
```
Expected: install completes. If PowerShell execution policy blocks activation, use `.\.venv\Scripts\python ...` directly (no activation required).

- [ ] **Step 3: Verify the environment**

Run:
```powershell
.\.venv\Scripts\python --version
.\.venv\Scripts\python -m pip check
```
Expected: Python 3.11.x; `No broken requirements found.`

- [ ] **Step 4: Record blocker handling**

If `pip install` fails (notably `supabase==2.34.1` on Windows/Python 3.11), stop and record the exact error in the handoff. Do not silently drop the pin (proposal section 6 pins it); runtime use is already gated by `FILE_STORE=supabase`.

- [ ] **Step 5: Commit**

N/A (workspace is not a git repo). If git is initialized later: `git add .gitignore .env.example requirements.txt core/__init__.py agent/__init__.py scripts/__init__.py tests/__init__.py` and commit `chore: scaffold phase 0 foundation`.

### Task 2: Domain error type

**Files:**
- Create: `core/errors.py`
- Test: `tests/test_errors.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `core.errors.DomainError(code: str, message: str)` with `.code` and string message; used by `logs.tool_log` and later `core/`.

- [ ] **Step 1: Write the failing test**

```python
from core.errors import DomainError


def test_domain_error_exposes_code_and_message():
    err = DomainError("BAD_URI", "URI không hợp lệ")

    assert err.code == "BAD_URI"
    assert str(err) == "URI không hợp lệ"
    assert isinstance(err, Exception)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python -m pytest tests/test_errors.py -v`
Expected: FAIL with import/module error (`core.errors` or `DomainError` missing).

- [ ] **Step 3: Implement `DomainError` in `core/errors.py`**

Implement the minimal pure-Python exception:
```python
class DomainError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)
```
No MCP/LangChain imports.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python -m pytest tests/test_errors.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

N/A unless git is initialized. Suggested message: `feat: add DomainError`.

### Task 3: Minimal PII redaction

**Files:**
- Create: `observability.py`
- Test: `tests/test_redact_pii.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `observability.redact_pii(data, key=None)` that returns a redacted copy (dict/list recursion, masked sensitive keys, masked MST/phone patterns in strings).

- [ ] **Step 1: Write the failing tests**

```python
from observability import redact_pii


def test_redact_pii_masks_sensitive_keys_recursively():
    data = {
        "vendor": "ACME",
        "mst_nguoi_ban": "0101234567",
        "nested": {"phone": "+84901234567", "note": "ok"},
        "items": [{"tax_code": "1234567890"}],
    }

    redacted = redact_pii(data)

    assert redacted["vendor"] == "ACME"
    assert redacted["mst_nguoi_ban"] != "0101234567"
    assert redacted["nested"]["phone"] != "+84901234567"
    assert redacted["nested"]["note"] == "ok"
    assert redacted["items"][0]["tax_code"] != "1234567890"


def test_redact_pii_masks_mst_and_phone_patterns_in_strings():
    text = "MST 0101234567 lien he +84901234567"

    redacted = redact_pii(text)

    assert "0101234567" not in redacted
    assert "+84901234567" not in redacted
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python -m pytest tests/test_redact_pii.py -v`
Expected: FAIL because `observability.redact_pii` is missing.

- [ ] **Step 3: Implement `redact_pii` in `observability.py`**

Implement a small pure function (no Langfuse import): treat keys containing `mst`, `tax_code`, `phone`, `password`, `secret`, `api_key`, `token` as sensitive and replace their values with `"***"` (or equivalent stable mask). For strings, mask 10- or 13-digit sequences and `+84` phone-like sequences. Recurse dict/list/tuple; return other values unchanged. Do not mutate the input.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python -m pytest tests/test_redact_pii.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

N/A unless git is initialized. Suggested message: `feat: add minimal PII redaction`.

### Task 4: Config skeleton

**Files:**
- Create: `config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: `.env` / environment variables (A.14 names).
- Produces: `config.Settings` (pydantic-settings) with A.14 fields and `llm_base_url`/`llm_api_key`/`llm_model` properties; safe to import without a populated `.env`.

- [ ] **Step 1: Write the failing tests**

```python
from config import Settings


def test_settings_has_a14_fields_with_safe_defaults(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.chdir(tmp_path)

    s = Settings(_env_file=None)

    assert s.openai_base_url == ""
    assert s.openai_api_key == ""
    assert s.openai_model == ""
    assert s.file_store == "local"
    assert str(s.files_dir).endswith("data\\files") or str(s.files_dir).endswith("data/files")
    assert str(s.database_path).endswith("data\\ledger.db") or str(s.database_path).endswith("data/ledger.db")
    assert str(s.checkpoint_path).endswith("data\\checkpoints.db") or str(s.checkpoint_path).endswith("data/checkpoints.db")
    assert str(s.vector_store_dir).endswith("data\\rag") or str(s.vector_store_dir).endswith("data/rag")
    assert s.embed_model == "BAAI/bge-m3"
    assert s.rerank_model == "BAAI/bge-reranker-v2-m3"
    assert s.rag_min_score == 0.7


def test_settings_llm_alias_properties():
    s = Settings(openai_base_url="https://example.test/v1", openai_api_key="k", openai_model="m", _env_file=None)

    assert s.llm_base_url == "https://example.test/v1"
    assert s.llm_api_key == "k"
    assert s.llm_model == "m"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python -m pytest tests/test_config.py -v`
Expected: FAIL because `config.Settings` is missing.

- [ ] **Step 3: Implement `config.py` per A.14**

Create `Settings(BaseSettings)` with `model_config = SettingsConfigDict(env_file='.env', extra='ignore')` and the A.14 fields/defaults from the spec (`openai_*`, `asr_model`, `ocr_mode`, `file_store`, `files_dir`, `supabase_*`, `database_path`, `checkpoint_path`, `vector_store_dir`, `embed_model`, `rerank_model`, `rag_min_score`, `log_dir`). Add `llm_base_url`/`llm_api_key`/`llm_model` properties. Keep construction/import safe with missing `.env`; prefer `settings = Settings()` only if it cannot raise without secrets (all defaults are empty/safe) — otherwise use lazy accessor and document it.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python -m pytest tests/test_config.py -v`
Expected: PASS.

- [ ] **Step 5: Run the spec's config smoke check**

Run:
```powershell
.\.venv\Scripts\python -c "from config import Settings; s=Settings(_env_file=None); print(sorted(s.model_fields.keys()))"
```
Expected: prints field names including `openai_base_url`, `database_path`, `checkpoint_path`, `vector_store_dir`.

- [ ] **Step 6: Commit**

N/A unless git is initialized. Suggested message: `feat: add phase 0 config skeleton`.

### Task 5: Structured JSON logger

**Files:**
- Create: `logs.py`
- Test: `tests/test_logs.py`

**Interfaces:**
- Consumes: `observability.redact_pii`, `core.errors.DomainError`, `mcp.server.fastmcp.exceptions.ToolError` (for `tool_log` conversion), env `SERVICE_NAME`/`LOG_DIR` (or `logs/` default).
- Produces: `turn_id_var`, `thread_id_var`, `log_event(event, **fields)`, `ms_since(t0)`, `tool_log(tool, **args)` context manager, `log_tool_calls(request, handler)` async interceptor (A.13/A.3).

- [ ] **Step 1: Write the failing tests**

```python
import io
import json
import logging

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from core.errors import DomainError


def _reload_logs(monkeypatch, tmp_path, service_name="agent"):
    monkeypatch.setenv("SERVICE_NAME", service_name)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    import sys, importlib
    for mod in ["logs"]:
        sys.modules.pop(mod, None)
    import logs
    importlib.reload(logs)
    return logs


def test_log_event_writes_json_line_with_redaction(monkeypatch, tmp_path):
    logs = _reload_logs(monkeypatch, tmp_path)
    stream = io.StringIO()
    # capture emitted line deterministically
    handler = logging.StreamHandler(stream)
    logs._logger.addHandler(handler)
    try:
        logs.log_event("demo", mst_nguoi_ban="0101234567", note="ok")
    finally:
        logs._logger.removeHandler(handler)

    line = stream.getvalue().strip().splitlines()[-1]
    payload = json.loads(line)
    assert payload["event"] == "demo"
    assert payload["service"] == "agent"
    assert "ts" in payload
    assert payload["mst_nguoi_ban"] != "0101234567"
    assert payload["note"] == "ok"


def test_logger_uses_stderr_not_stdout(monkeypatch, tmp_path):
    logs = _reload_logs(monkeypatch, tmp_path)
    import sys
    stream_handlers = [h for h in logs._logger.handlers if isinstance(h, logging.StreamHandler)]
    assert stream_handlers
    assert any(getattr(h, "stream", None) is sys.stderr for h in stream_handlers)
    assert not any(getattr(h, "stream", None) is sys.stdout for h in stream_handlers)


def test_tool_log_logs_start_end_and_converts_domain_error(monkeypatch, tmp_path):
    logs = _reload_logs(monkeypatch, tmp_path)
    events = []
    handler = logging.Handler()
    handler.emit = lambda record: events.append(json.loads(record.getMessage()))
    logs._logger.addHandler(handler)
    try:
        with logs.tool_log("ping", message="hi"):
            pass
        with pytest.raises(ToolError) as exc:
            with logs.tool_log("ping", message="bad"):
                raise DomainError("BAD_INPUT", "nope")
    finally:
        logs._logger.removeHandler(handler)

    names = [e["event"] for e in events]
    assert "tool_start" in names
    assert "tool_end" in names
    assert "tool_error" in names
    err = [e for e in events if e["event"] == "tool_error"][-1]
    assert err["code"] == "BAD_INPUT"
    assert "BAD_INPUT" in str(exc.value)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python -m pytest tests/test_logs.py -v`
Expected: FAIL because `logs` module/functions are missing.

- [ ] **Step 3: Implement `logs.py` per A.13**

Implement the A.13 shape: `progress` logger (no propagation, INFO), stderr `StreamHandler` + UTF-8 `FileHandler` to `logs/<SERVICE>.jsonl` (create dir), `SERVICE` from `SERVICE_NAME` (default `agent`), `turn_id_var`/`thread_id_var` contextvars, `log_event`, `ms_since`, `tool_log`, and async `log_tool_calls(request, handler)`. `log_event` must emit `ts` (ISO 8601), `service`, `turn_id`, `thread_id`, `event`, then `redact_pii(fields)`. `tool_log` logs `tool_start`/`tool_end`; on `DomainError` logs `tool_error` including `code` and raises `ToolError(f"{e.code}: {e}")`; on other exceptions logs `tool_error` and re-raises. Never write to stdout.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python -m pytest tests/test_logs.py -v`
Expected: PASS.

- [ ] **Step 5: Run focused redaction/error/log regression together**

Run: `.\.venv\Scripts\python -m pytest tests/test_errors.py tests/test_redact_pii.py tests/test_logs.py -v`
Expected: PASS (covers P0-LOG-1 scope).

- [ ] **Step 6: Commit**

N/A unless git is initialized. Suggested message: `feat: add structured json logging`.

### Task 6: MCP smoke server/client with session kept open

**Files:**
- Create: `agent/mcp_client.py`
- Create: `scripts/smoke_mcp_server.py`
- Create: `scripts/smoke_mcp_client.py`
- Test: `tests/test_mcp_smoke.py`

**Interfaces:**
- Consumes: `logs.tool_log`, `logs.log_tool_calls`; pinned `mcp` FastMCP server API and `langchain-mcp-adapters` client API.
- Produces: `scripts.smoke_mcp_server` runnable as `python -m scripts.smoke_mcp_server` exposing `ping(message: str) -> dict`; `agent.mcp_client` helpers that open one stdio session via `MultiServerMCPClient.session(...)`, load tools with `load_mcp_tools(..., tool_interceptors=[log_tool_calls])`, and invoke `ping` once.

- [ ] **Step 1: Write the failing integration test**

```python
import json
import os
import subprocess
import sys
from pathlib import Path


def test_smoke_mcp_client_emits_tool_call_and_tool_end(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo) + os.pathsep + env.get("PYTHONPATH", "")
    env["LOG_DIR"] = str(tmp_path / "logs")

    proc = subprocess.run(
        [sys.executable, "-m", "scripts.smoke_mcp_client"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
    # stdout may contain the tool result; stderr may contain logs.
    # The MCP server itself must not print banners to stdout; client output is allowed.

    agent_log = tmp_path / "logs" / "agent.jsonl"
    server_log = tmp_path / "logs" / "smoke-mcp.jsonl"
    assert agent_log.exists()
    assert server_log.exists()

    agent_events = [json.loads(line) for line in agent_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    server_events = [json.loads(line) for line in server_log.read_text(encoding="utf-8").splitlines() if line.strip()]

    assert any(e["event"] == "tool_call" and e.get("tool") == "ping" for e in agent_events)
    assert any(e["event"] == "tool_end" and e.get("tool") == "ping" for e in server_events)
    assert '"ok": true' in proc.stdout.lower() or '"ok":true' in proc.stdout.lower()
    assert "hello" in proc.stdout.lower()


def test_smoke_server_has_no_stdout_print_calls():
    repo = Path(__file__).resolve().parents[1]
    source = (repo / "scripts" / "smoke_mcp_server.py").read_text(encoding="utf-8")
    assert "print(" not in source
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python -m pytest tests/test_mcp_smoke.py -v`
Expected: FAIL because smoke scripts/client module do not exist yet.

- [ ] **Step 3: Implement `scripts/smoke_mcp_server.py`**

Implement a throwaway FastMCP stdio server:
- `from mcp.server.fastmcp import FastMCP`
- `mcp = FastMCP("smoke")`
- `@mcp.tool()` `def ping(message: str) -> dict:` returns `{"ok": True, "echo": message}` wrapped in `logs.tool_log("ping", message=message)`.
- `if __name__ == "__main__":` set default `SERVICE_NAME` to `smoke-mcp` when absent, then `mcp.run()` (stdio).
No DB/model loading/no prints.

- [ ] **Step 4: Implement `agent/mcp_client.py` Phase 0 skeleton**

Implement the A.3-shaped client skeleton (real, minimal):
- `MultiServerMCPClient` connection for `smoke` server using stdio command `[sys.executable, "-m", "scripts.smoke_mcp_server"]` and env containing `SERVICE_NAME=smoke-mcp` (plus current env as needed).
- `async def run_smoke(message: str = "hello") -> dict` that uses `AsyncExitStack`, enters `client.session("smoke")` once, calls `load_mcp_tools(session, server_name="smoke", handle_tool_errors=False, tool_interceptors=[log_tool_calls])`, finds `ping`, invokes it once, then returns the result.
- Keep session open only for the duration of the smoke call; do not create a session per tool call.

Use the pinned API shape verified during spec (`MultiServerMCPClient.session`, `load_mcp_tools`). If the pinned version requires a slightly different argument name, adapt to the actual 0.3.2 signature but keep the same behavior.

- [ ] **Step 5: Implement `scripts/smoke_mcp_client.py`**

Small CLI wrapper:
- load `.env` if present (`dotenv.load_dotenv()`).
- `asyncio.run(...)` calling `agent.mcp_client.run_smoke()`.
- print the result to stdout (client-side only) and exit 0; on exception print a clear error to stderr and exit 1.

- [ ] **Step 6: Run test to verify it passes**

Run: `.\.venv\Scripts\python -m pytest tests/test_mcp_smoke.py -v`
Expected: PASS. This is the automated evidence for P0-MCP-1/P0-MCP-2 shape.

- [ ] **Step 7: Run the manual smoke command from spec**

Run:
```powershell
.\.venv\Scripts\python -m scripts.smoke_mcp_client
```
Expected: exit 0; output contains the ping result. Then confirm `logs/agent.jsonl` has `tool_call` and `logs/smoke-mcp.jsonl` has `tool_end` for `ping`.

- [ ] **Step 8: Commit**

N/A unless git is initialized. Suggested message: `feat: add mcp stdio smoke`.

### Task 7: LLM endpoint check script (2A gate)

**Files:**
- Create: `scripts/check_llm.py`
- Test: `tests/test_check_llm.py`

**Interfaces:**
- Consumes: `.env` / env vars `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`; `langchain_openai.ChatOpenAI`.
- Produces: `python scripts/check_llm.py` exits 0 only when tool-calling and structured-output checks pass; prints endpoint-returned model name.

- [ ] **Step 1: Write the failing tests for config/error behavior**

```python
import os
import subprocess
import sys
from pathlib import Path


def test_check_llm_fails_clearly_when_env_missing(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.pop("OPENAI_BASE_URL", None)
    env.pop("OPENAI_API_KEY", None)
    env.pop("OPENAI_MODEL", None)
    env["PYTHONPATH"] = str(repo) + os.pathsep + env.get("PYTHONPATH", "")
    # run in empty temp cwd so repo .env is not picked up
    proc = subprocess.run(
        [sys.executable, str(repo / "scripts" / "check_llm.py")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert proc.returncode != 0
    combined = (proc.stdout + proc.stderr).lower()
    assert "openai_base_url" in combined
    assert "openai_api_key" in combined
    assert "openai_model" in combined
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\.venv\Scripts\python -m pytest tests/test_check_llm.py -v`
Expected: FAIL because `scripts/check_llm.py` does not exist.

- [ ] **Step 3: Implement `scripts/check_llm.py`**

Implement script with clear structure:
- `load_dotenv()`.
- Read required envs (`OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`); if any missing, print a clear error listing missing names and `sys.exit(1)`.
- Build `ChatOpenAI(base_url=..., api_key=..., model=..., temperature=0)`.
- **Check 1 (tool calling):** define a small tool (e.g. `add(a:int,b:int)->int`) / bind tool and prompt so the model must emit a tool call; verify tool call name/args are present.
- **Check 2 (structured output):** define a small Pydantic schema (e.g. `IntentProbe` with `intent: Literal["ghi_so","hoi_dap"]` and `confidence: float`) and use `with_structured_output(...)` (or the pinned LangChain API that works) to get validated output.
- Print `model_name=<value>` from response metadata (or fail if unavailable).
- Exit 0 only when both checks pass; otherwise print reason and exit 1.

Use synthetic prompts only. Do not send real invoice data.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\.venv\Scripts\python -m pytest tests/test_check_llm.py -v`
Expected: PASS.

- [ ] **Step 5: Run real gate (2A)**

Run (after setting real `.env` values):
```powershell
.\.venv\Scripts\python scripts/check_llm.py
```
Expected: prints the endpoint-returned model name; reports tool-calling check PASS; reports structured-output check PASS; exit code 0. Record the output as P0-LLM-1/2 evidence.

- [ ] **Step 6: Commit**

N/A unless git is initialized. Suggested message: `feat: add llm endpoint smoke check`.

### Task 8: Final Phase 0 verification and handoff notes

**Files:**
- Modify: none (unless a small fix is required)
- Create/Update: handoff notes in the final response (no README required by Phase 0)

**Interfaces:**
- Consumes: all Phase 0 deliverables.
- Produces: verified evidence for P0-ENV/P0-CFG/P0-LOG/P0-MCP/P0-LLM.

- [ ] **Step 1: Run automated verification suite**

Run:
```powershell
.\.venv\Scripts\python -m pytest -q
```
Expected: all tests pass.

- [ ] **Step 2: Run acceptance commands**

Run:
```powershell
.\.venv\Scripts\python -m pip check
.\.venv\Scripts\python -m scripts.smoke_mcp_client
.\.venv\Scripts\python scripts/check_llm.py
```
Expected: all pass. The last command uses real credentials (2A) and prints model name.

- [ ] **Step 3: Confirm log evidence**

Check `logs/agent.jsonl` and `logs/smoke-mcp.jsonl` for the latest smoke run:
- agent log contains `tool_call` for `ping`.
- smoke-mcp log contains `tool_end` for `ping`.

- [ ] **Step 4: Confirm no scope creep**

Verify no Phase 1 artifacts were added: no `servers/speech|invoice|ledger|regulation`, no LangGraph app graph, no DB migrations, no FastAPI/Streamlit app.

- [ ] **Step 5: Report handoff**

Report: files created, commands run, P0-* results, real model name returned by `check_llm.py`, any blockers (especially supabase install on Windows or endpoint limitations). Do not start Phase 1.
