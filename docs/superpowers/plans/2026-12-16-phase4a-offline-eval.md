# Phase 4a Offline Eval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One command that measures extraction, the nine A.4 rules, the write gate (G0/G2/default) on 200 synthetic invoices, and regulation retrieval (R1/R2/R3/R3r + threshold sweep) on ≥ 50 questions, without calling an LLM.

**Architecture:** A new `eval/` package: `eval/invoices.py` (extract → validate → gate per labelled invoice), `eval/rag.py` (rank per mode, metrics, sweep), `eval/run_eval.py` (argparse subcommands, Markdown table, JSON file). Production code gets two seams: `agent.nodes.gate_decision` (pure gate) and `servers.regulation.rank` (ranked candidates per mode).

**Tech Stack:** Python 3.11, pytest, existing `core/`, `servers/`, `scripts/gen_invoices.py`; no new dependency.

**Spec:** `docs/superpowers/specs/2026-12-16-phase4a-offline-eval-design.md`

## Global Constraints

- No LLM call anywhere in `eval/` (no `agent.brain`, no endpoint).
- Tests never load real embedding, reranker or VLM models: reuse `FakeEmbeddings` / `KeywordReranker` from `tests/test_regulation_search.py` and pass `reader=None`.
- Labels' reference date: `date.fromisoformat(label["generated_on"])`; settings: `Settings(_env_file=None, shop_tax_id=SHOP_TAX_ID)` with `SHOP_TAX_ID` from `scripts.gen_invoices`.
- Mode names exactly: `G0_no_hitl`, `G2_rules`, `G_default`; `R1_bm25`, `R2_dense`, `R3_hybrid`, `R3r_hybrid_rerank`.
- Results JSON goes to `eval/results/` (add `eval/results/` to `.gitignore`).
- `search_rules` tool name, parameters and returned fields stay unchanged.
- Proposal edits go to both `.md` and `.docx` and get a Phụ lục B row (repo convention).

## Review Focus

- Running the invoice eval months after generation: `DATE_RANGE` must not flip; reference date is `generated_on` (test in Task 2).
- A label whose PDF/XML file is missing, or extraction raising `DomainError`: record `error`, decision `reject`, run continues (test in Task 2).
- A PDF without text layer while `--images` is off (`reader=None`): recorded as `error:VLM_NEEDED`, not a crash (test in Task 2).
- Out-of-scope questions under R1–R3, which cannot refuse: refusal reported as `None`, not 0 (test in Task 3).
- Expected Điều given as `"Phụ lục I"` and `"9"`: compared as strings exactly like `check_rag._is_hit` (test in Task 3).

---

### Task 1: Pure gate seam

**Files:**
- Modify: `agent/nodes.py` (module-level function; `Nodes.gate` at ~line 231 calls it)
- Test: `tests/test_gate_decision.py`

**Interfaces:**
- Produces: `gate_decision(invoice: Invoice, checks: list[CheckResult], category_conf: float, settings: Settings) -> tuple[Literal["auto", "review", "reject"], list[str]]`. `reject` returns only the fatal codes; otherwise reasons in the current order (failed codes, `low_conf:<field>`, `low_conf:category`, `over_limit`, `source:image`).

- [ ] **Step 1: Write the failing tests** in `tests/test_gate_decision.py`:
  - `test_clean_invoice_auto`: invoice with all `HEADER_FIELDS` conf 1.0, total 1_000_000, source `"xml"`, no failed check, `category_conf=1.0` → `("auto", [])`.
  - `test_fatal_rule_rejects`: one failed `TOTAL_UNREADABLE` (`severity="reject"`) plus failed `TOTAL_MATCH` → `("reject", ["TOTAL_UNREADABLE"])`.
  - `test_reasons_order`: failed `TOTAL_MATCH`, `field_conf={}`, `category_conf=0.1`, total 9_000_000, source `"image"` → decision `"review"`, reasons start with `"TOTAL_MATCH"`, contain `"low_conf:seller_tax_id"`, end with `["low_conf:category", "over_limit", "source:image"]`.
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_gate_decision.py -v` → FAIL (`ImportError: gate_decision`).
- [ ] **Step 3: Implement `gate_decision`** in `agent/nodes.py` by moving the body of `Nodes.gate`; `Nodes.gate` keeps `log_event("stage", node="gate")` and maps `reject` to `{"decision": "reject", "reasons": ..., "outcome": "rejected_rule"}`.
- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest tests/test_gate_decision.py tests/test_graph.py -q` → all pass.
- [ ] **Step 5: Commit** `refactor(agent): pure gate_decision for offline eval`.

### Task 2: Invoice eval (extraction, rules, gate modes)

**Files:**
- Create: `eval/__init__.py`, `eval/invoices.py`
- Modify: `.gitignore` (`eval/results/`)
- Test: `tests/test_eval_invoices.py`

**Interfaces:**
- Consumes: `gate_decision` (Task 1); `servers.invoice.extract_from_bytes(data, settings, reader) -> {"invoice": dict, "meta": {...}}`; `core.accounting_rules.validate`; `scripts.gen_invoices.generate, SHOP_TAX_ID, FONT_DIR`.
- Produces:
  - `COMPARED_FIELDS = ("seller_tax_id", "buyer_tax_id", "invoice_symbol", "invoice_number", "invoice_date", "subtotal", "vat_amount", "total_amount")`
  - `GATE_MODES = ("G0_no_hitl", "G2_rules", "G_default")`
  - `eval_invoice(label: dict, path: Path, reader) -> dict` with keys `id, source, error (str|None), fields (dict[str,bool]), rules_expected, rules_got, decisions (dict[mode, "auto"|"review"|"reject"]), wrong (bool)`.
  - `run_invoices(root: Path, kinds: list[str], reader=None) -> list[dict]` — kinds ⊂ `{"xml", "pdf", "jpg"}`; one record per (label, kind) whose file exists, and an `error: "MISSING_FILE"` record when it does not.
  - `summarize_invoices(records: list[dict]) -> dict` with, per source: `n`, `errors`, `field_acc` (per field), `invoice_exact` (all fields right), per rule code `precision`/`recall` (vs `expected_failed`), and per gate mode `silent_error_rate` (wrong ∧ auto / n), `review_rate` (≠ auto / n).

Comparison rule: strings compared after `.strip()`; `None` equals only `None`; money as int. `wrong = label["fault"] != "ok" or not all(fields.values())`. On error: `fields` all False, `rules_got = []`, every mode `reject` (nothing to write), `wrong = True`.

- [ ] **Step 1: Write failing tests** in `tests/test_eval_invoices.py` with a module fixture `synth` = `generate(12, tmp_path, seed=3, today=date(2026, 12, 13), bilingual_share=0.3, font_dir=FONT_DIR)` (skip if `FONT_DIR` lacks `arial.ttf`):
  - `test_xml_extraction_matches_labels`: `run_invoices(root, ["xml"])` → every record `error is None` and all fields True.
  - `test_rules_match_expected_failed`: each xml record `sorted(rules_got) == label["expected_failed"]`.
  - `test_reference_date_is_generated_on`: copy an `old_date` label, set its `generated_on` to its `invoice_date` + 5 days, call `eval_invoice` on its xml → `DATE_RANGE` not in `rules_got`.
  - `test_g0_silent_errors_equal_faulty_share`: summary for xml: `G0_no_hitl.silent_error_rate == share of labels with fault != "ok"`, `G2_rules.silent_error_rate == 0`.
  - `test_missing_file_recorded`: delete one xml → record `error == "MISSING_FILE"`, all decisions `"reject"`, run continues.
  - `test_pdf_without_text_needs_vlm`: write a PDF with no text layer (render a blank page with `pypdfium2`/`pillow` already installed) as `pdf/<id>.pdf`, `reader=None` → `error == "VLM_NEEDED"`.
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_eval_invoices.py -v` → FAIL (module missing).
- [ ] **Step 3: Implement** `eval/invoices.py`. Extraction errors: catch `DomainError` → `error = e.code`; `reader=None` with a non-text PDF or image → raise/record `VLM_NEEDED` before calling the reader (check `sniff` + `parse_pdf_text` returning None).
- [ ] **Step 4: Run** the test file → PASS; then full suite `.venv/Scripts/python -m pytest -q` → no new failures.
- [ ] **Step 5: Commit** `feat(eval): invoice extraction, rule and gate metrics on synthetic invoices`.

### Task 3: Retrieval modes and RAG eval

**Files:**
- Modify: `servers/regulation.py` (`rank`, `_search` uses it, `search_rules` docstring)
- Create: `eval/rag.py`
- Modify: `eval/regulation_questions.nd254.jsonl` (add `loai`, new questions)
- Test: `tests/test_regulation_search.py` (add rank tests), `tests/test_eval_rag.py`

**Interfaces:**
- Produces in `servers/regulation.py`: `RANK_MODES = ("R1_bm25", "R2_dense", "R3_hybrid", "R3r_hybrid_rerank")`; `rank(query: str, mode: str, n: int = N_CANDIDATES) -> list[dict]` — items carry `chunk_id, van_ban, dieu, khoan, text` (+ `bm25_rank`/`dense_rank` when present, `rerank: float` for R3r), best first; unknown mode → `DomainError("BAD_REQUEST")`.
- Produces in `eval/rag.py`:
  - `run_rag(questions: list[dict], modes: list[str], k: int = 5) -> list[dict]` — record per (question, mode): `id, loai, mode, ranks` (1-based rank of first item matching `(expected_doc, expected_dieu)`, `None` if absent in top `n`), `all_found_at` (rank by which all of primary + `also_expected` are found, `None` if not), `top_rerank` (R3r only).
  - `summarize_rag(records, thresholds=(0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)) -> dict` — per mode and per `loai` (`a`, `b`, `d`): `hit@1`, `hit@3`, `hit@5`, `mrr`, `all@5` (b only); `refusal` for `d` = share with `top_rerank < 0.7` for R3r and `None` for other modes; `sweep` (R3r only): per threshold `in_scope_ok` (rank ≤ 5 and `top_rerank ≥ t`) and `out_scope_refused`.

Question file format (one JSON per line, existing keys kept): add `"loai": "a"|"b"|"d"`; type b adds `"also_expected": [{"doc": "...", "dieu": "..."}]`.

- [ ] **Step 1: Write failing tests**:
  - in `tests/test_regulation_search.py` (reuse fixture `regulation`): `test_rank_modes_return_ranked_chunks` — every mode in `RANK_MODES` returns a non-empty list for the fixture's in-scope query, R3r items have `rerank`, results sorted by `rerank` desc; `test_rank_unknown_mode` → `DomainError` code `BAD_REQUEST`; existing tests unchanged and still pass.
  - in `tests/test_eval_rag.py`, monkeypatch `eval.rag.rank` with a stub returning fixed lists: `test_hit_and_mrr` (first match at rank 2 → `hit@1 = 0`, `hit@3 = 1`, `mrr = 0.5`); `test_phu_luc_dieu_matches_string` (`expected_dieu: "Phụ lục I"`); `test_refusal_none_for_modes_without_scores` (`d` question under `R1_bm25` → `refusal is None`); `test_sweep_counts` (two in-scope with `top_rerank` 0.65/0.85, one out-of-scope 0.4 → at 0.7: `in_scope_ok = 0.5`, `out_scope_refused = 1.0`); `test_all_found_at_for_type_b`.
- [ ] **Step 2: Run** both test files → new tests FAIL.
- [ ] **Step 3: Implement `rank`**: move the BM25 / dense / `rrf` / reranker code out of `_search`; R1 = BM25 order (scores > 0), R2 = `similarity_search`, R3 = `rrf(bm25, dense)`, R3r = R3 rescored by reranker. `_search` becomes validation → `rank(query, "R3r_hybrid_rerank")[:top_k]` → kept/annotate/log as today. Update the `search_rules` docstring to "NĐ 254/2026/NĐ-CP và TT 91/2026/TT-BTC".
- [ ] **Step 4: Implement `eval/rag.py`**; run both test files → PASS.
- [ ] **Step 5: Extend the question set** to ≥ 50 lines: tag existing 23 (`q18`–`q20` → `d`, rest `a` unless multi-hop); add ≥ 20 type-a, ≥ 6 type-b (TT 91 Điều that cite a NĐ 254 Khoản, e.g. TT 91 Điều 4 ↔ NĐ 254 Điều 16), ≥ 4 type-d. For every expected pair, confirm the Điều text answers the question by grepping `data/regulations/*.docx` text (python-docx) before writing the line. Validate: every line parses, ids unique, `loai` present, non-`d` lines have `expected_doc` + `expected_dieu`.
- [ ] **Step 6: Run** full suite → no new failures. **Commit** `feat(eval): retrieval modes R1-R3r, RAG metrics and threshold sweep; 50+ regulation questions`.

### Task 4: `run_eval` CLI, real run, results in docs

**Files:**
- Create: `eval/run_eval.py`
- Test: `tests/test_eval_cli.py`
- Modify: `README.md`, `README.vi.md` (section "Evaluation results" / "Kết quả đánh giá"), proposal `.md` + `.docx` (mục 9 phase 4 row status, Phụ lục B row; `RAG_MIN_SCORE` text in A.10/A.12 only if the sweep changes it), `.env.example` only if the threshold changes.

**Interfaces:**
- Consumes: `run_invoices`, `summarize_invoices` (Task 2); `run_rag`, `summarize_rag`, `RANK_MODES` (Task 3).
- Produces: `main(argv: list[str] | None = None) -> int`; subcommands
  - `invoices [--dir data/synth_invoices] [--kinds xml,pdf] [--images]` (`--images` adds `jpg` and passes `servers.invoice._reader()`),
  - `rag [--questions eval/regulation_questions.nd254.jsonl] [--modes R1_bm25,R2_dense,R3_hybrid,R3r_hybrid_rerank] [--k 5]`;
  both print Markdown tables to stdout (UTF-8) and write `eval/results/<sub>-<YYYYMMDD-HHMM>.json` = `{"summary": ..., "records": [...]}`; exit 0, or 1 when every record errored.

- [ ] **Step 1: Write failing tests** in `tests/test_eval_cli.py`: monkeypatch `eval.run_eval.run_invoices`/`run_rag` with stubs; `test_invoices_writes_json_and_table` (tmp results dir via `--out-dir`, file exists, stdout has a `| field |` table header); `test_rag_unknown_mode_exits_2` (argparse error); `test_all_errors_exit_1`.
- [ ] **Step 2: Run** → FAIL; **Step 3: implement**; **Step 4: run** → PASS, full suite green.
- [ ] **Step 5: Real run**: `.venv/Scripts/python -m eval.run_eval invoices` and `.venv/Scripts/python -m eval.run_eval rag`. Expected: invoices finish with 0 `MISSING_FILE`; `G2_rules` silent error on xml = 0. If not, stop and report the failing ids (do not tune data to pass).
- [ ] **Step 6: Threshold decision**: from the sweep pick the threshold that keeps `out_scope_refused = 1.0` with the highest `in_scope_ok`; if it differs from 0.7, change the default in `config.py` and `.env.example`, else keep 0.7. Record the numbers either way.
- [ ] **Step 7: Docs**: add the two result tables (with date, commit, question count, and the note "gate measured with `category_conf=1.0`; synthetic data, numbers optimistic") to both READMEs; proposal mục 9 phase 4 row: "4a đã làm 16/12/2026 …"; Phụ lục B row; mirror to `.docx` (python-docx, keep styles, then diff text against md).
- [ ] **Step 8: Commit** `feat(eval): run_eval CLI and phase 4a results`.

## Next plan (phase 4b, needs LLM quota)

E3 SQL (50 questions with answers from the demo ledger, `S0` vs `S1`), 100 end-to-end samples (task success by final DB state, tool selection accuracy), README failure cases, architecture diagram, demo video. Decide speech (goal 1) before 4b.
