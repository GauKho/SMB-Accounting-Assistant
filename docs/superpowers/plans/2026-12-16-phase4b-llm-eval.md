# Phase 4b LLM Eval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure the free-SQL branch (S0 vs S1, 50 questions) and 100 end-to-end posting turns on the real LLM, with results in README and the proposal.

**Architecture:** `eval/sql.py` and `eval/e2e.py` drive a real `AgentSession` (MCP servers over stdio, real brain) and read the graph state after each turn; pure helpers (`result_match`, `judge_turn`, sample building) carry the logic and are unit-tested with fakes. `eval/run_eval.py` gains `sql` and `e2e` subcommands.

**Tech Stack:** Python 3.11, pytest, existing `agent.session.AgentSession`, `scripts.smoke.smoke_qa.fill_params`, `scripts.gen_invoices.SHOP_TAX_ID`.

**Spec:** `docs/superpowers/specs/2026-12-16-phase4b-llm-eval-design.md`

## Global Constraints

- Unit tests make no LLM call and start no MCP server; real runs only from the CLI.
- Mode names exactly: `S0_no_retry` (sql_max_attempts=1), `S1_retry` (3).
- E2E never touches `data/ledger.db` or `data/ledger_demo.db`: it uses `eval/results/e2e-<YYYYMMDD-HHMM>/`.
- A quota error stops the run and keeps partial results (`"stopped": "quota"` in the summary).
- Proposal edits go to `.md` and `.docx` with a Phụ lục B row.

## Review Focus

- Model adds extra columns (e.g. category name next to the sum): still a match (test in Task 2).
- Model returns floats like `1234.0` or rounded VND: integers compared after rounding (test in Task 2).
- Question routed to `qa_agent` instead of `gen_sql`: counted as route miss, not a crash (test in Task 2).
- Turn paused twice (review after an edit) or clarify: loop bounded at 3 resumes, clarify = intent failure (test in Task 3).
- `future_date` label no longer in the future today: cleanliness recomputed with today's date (test in Task 3).

---

### Task 1: `sql_max_attempts` setting

**Files:** Modify `config.py`, `agent/nodes.py` (`after_sql`, the reply text using `MAX_SQL`); Test `tests/test_report_graph.py` (add one test).

**Interfaces:** Produces `Settings.sql_max_attempts: int = 3`; `MAX_SQL` constant removed.

- [ ] **Step 1:** Add `test_sql_max_attempts_one_stops_after_first_error` in `tests/test_report_graph.py`: settings with `sql_max_attempts=1`, FakeBrain with one bad SQL draft → one `gen_sql` call, outcome is the SQL-failed reply mentioning "1 lần".
- [ ] **Step 2:** Run it → FAIL (extra gen_sql call / field missing).
- [ ] **Step 3:** Implement; `.env.example` gets `SQL_MAX_ATTEMPTS=3` with a one-line comment.
- [ ] **Step 4:** Run `tests/test_report_graph.py` → PASS. **Commit** `feat(agent): SQL_MAX_ATTEMPTS setting for E3 ablation`.

### Task 2: SQL eval

**Files:** Create `eval/sql.py`, `eval/sql_questions.jsonl` (50 lines); Test `tests/test_eval_sql.py`.

**Interfaces:**
- `result_match(got_rows: list[list], exp_rows: list[tuple], ordered: bool) -> bool`
- `async run_sql_eval(session, questions: list[dict], db: Path, today: date, mode: str) -> tuple[list[dict], str | None]` — record per question: `id, mode, routed (bool), intent, attempts, sql, error_code, match (bool), ms, reply`; second value `"quota"` when stopped early.
- `summarize_sql(records) -> dict` per mode: `n, routed, ex_acc, ex_acc_routed, mean_attempts, errors (code → count), ms_mean, ms_p95`.
- Question line: `{"id", "question", "expected_sql", "ordered": bool, "kind"}`; `expected_sql` runs on `v_entries` / `v_invoice_items` / `entries` with `fill_params` names.

- [ ] **Step 1: Tests** with a `FakeSession` (`start()` returns `TurnResult`; `app.aget_state()` returns an object with `.values`): `test_extra_columns_match`, `test_float_rounding_match`, `test_ordered_vs_unordered`, `test_row_count_mismatch`, `test_route_miss_counts_wrong`, `test_quota_stops_and_keeps_partial`, `test_questions_file_runs_on_demo_db` (skip if `data/ledger_demo.db` absent: 50 lines, unique ids, every `expected_sql` executes and returns ≥ 1 row).
- [ ] **Step 2:** Run → FAIL. **Step 3:** implement + write the 50 questions (comparisons between periods, shares/percentages, item-level via `v_invoice_items`, multi-condition filters, counts; matching the `truy_van_tu_do` definition in `agent/prompts/parse_intent.md`). **Step 4:** Run → PASS. **Commit** `feat(eval): E3 SQL eval with execution accuracy`.

### Task 3: End-to-end posting eval

**Files:** Create `eval/e2e.py`; Test `tests/test_eval_e2e.py`.

**Interfaces:**
- `COMMANDS: tuple[str, ...]` (10 phrasings).
- `build_samples(root: Path, n_xml: int = 50, n_pdf: int = 50) -> list[dict]` — distinct invoices, `{id, kind, path, command, label}`.
- `is_clean(label: dict, today: date) -> bool` — `validate(Invoice(**label["invoice"]), today, Settings(_env_file=None, shop_tax_id=SHOP_TAX_ID))` has no failure.
- `judge_turn(label, clean, paused_review, rows: list[dict]) -> dict` — `task_success, silent_error, category_ok (None if nothing written)`.
- `async run_e2e(session, samples, db: Path, today: date) -> tuple[list[dict], str | None]` — record: `id, kind, intent, paused_review, clarify, resumes, entries, task_success, silent_error, category_ok, ms`.
- `summarize_e2e(records) -> dict` per kind and total: `n, intent_ok, task_success, silent_error, review_rate, category_acc, ms_mean, ms_p95`.

- [ ] **Step 1: Tests**: `test_build_samples_distinct`, `test_is_clean_uses_today` (future_date label dated 3 days after generation, today = generation + 5 → clean), `test_judge_clean_written`, `test_judge_faulty_written_without_review_is_silent`, `test_review_policy_approves_clean_rejects_faulty` (FakeSession pauses with review then completes), `test_clarify_counts_intent_failure`, `test_resume_loop_bounded`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** implement (DB rows read with `sqlite3` read-only by `invoice_number` + seller tax id). **Step 4:** Run → PASS. **Commit** `feat(eval): end-to-end posting eval with simulated reviewer`.

### Task 4: CLI, real runs, docs

**Files:** Modify `eval/run_eval.py`, `tests/test_eval_cli.py`, READMEs, proposal `.md`/`.docx`.

- [ ] **Step 1: Tests**: `test_sql_subcommand_modes` (stub `run_sql_eval`; table header `| mode |`; JSON written), `test_e2e_uses_temp_ledger` (stub; the settings passed have `database_path` under `--out-dir`, not `data/`).
- [ ] **Step 2–4:** RED, implement `sql [--db data/ledger_demo.db] [--modes S0_no_retry,S1_retry] [--limit N]` and `e2e [--src data/synth_invoices] [--n-xml 50 --n-pdf 50]`, GREEN.
- [ ] **Step 5:** `python -m scripts.check_llm` passes, then real runs: `sql` (both modes), `e2e`. Expected: no crash; quota stop is reported, not hidden.
- [ ] **Step 6:** Results into README (EN, VI), proposal mục 9 (phase 4 row: 4b), Phụ lục B row; mirror `.docx`. **Commit** `feat(eval): sql and e2e subcommands; phase 4b results`.
