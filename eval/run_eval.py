"""Eval runner. invoices and rag call no LLM (phase 4a); sql and e2e use the real agent and LLM (phase 4b).

    python -m eval.run_eval invoices [--kinds xml,pdf] [--images]
    python -m eval.run_eval rag [--modes R1_bm25,R2_dense,R3_hybrid,R3r_hybrid_rerank]
    python -m eval.run_eval sql [--modes S0_no_retry,S1_retry] [--limit N]     # real LLM (phase 4b)
    python -m eval.run_eval e2e [--n-xml 50 --n-pdf 50]                        # real LLM (phase 4b)
    python -m eval.run_eval qa [--questions A.jsonl B.jsonl] [--repeats K]      # real LLM: answers to E1 questions
    python -m eval.run_eval qa --judge eval/results/qa-*.json [--questions ...]  # LLM judge on saved answers
    python -m eval.run_eval route [--questions ...] [--repeats K]              # real LLM: parse_intent routing only

Prints Markdown tables and writes eval/results/<sub>-<YYYYMMDD-HHMM>.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date, datetime
from pathlib import Path

from config import Settings
from eval.e2e import build_samples, run_e2e, summarize_e2e

from eval.invoices import COMPARED_FIELDS, GATE_MODES, run_invoices, summarize_invoices
from eval.rag import RANK_MODES, run_rag, summarize_rag
from eval.rag_answer import rescore, run_answer_eval, summarize_answers
from eval.route import run_route_eval, summarize_route
from eval.sql import DEFAULT_SQL_MODES, SQL_MODES, run_sql_eval, summarize_sql
from scripts.gen_invoices import SHOP_TAX_ID


def open_session(settings, servers):
    from agent.session import AgentSession, ignore_close_errors

    ignore_close_errors()
    return AgentSession(settings, servers=servers, tag="eval")


def _fmt(v) -> str:
    return "–" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))


def _table(header: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_fmt(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def _invoice_tables(summary: dict) -> str:
    kinds = list(summary)
    parts = [_table(["field", *kinds], [[f, *(summary[k]["field_acc"][f] for k in kinds)] for f in COMPARED_FIELDS]
                    + [["invoice_exact", *(summary[k]["invoice_exact"] for k in kinds)],
                       ["n", *(summary[k]["n"] for k in kinds)],
                       ["errors", *(json.dumps(summary[k]["errors"]) for k in kinds)]])]
    codes = sorted({c for k in kinds for c in summary[k]["rules"]})
    parts.append(_table(["rule", *(f"{k} P/R" for k in kinds)],
                        [[c, *(f"{_fmt(summary[k]['rules'].get(c, {}).get('precision'))}/"
                               f"{_fmt(summary[k]['rules'].get(c, {}).get('recall'))}" for k in kinds)] for c in codes]))
    parts.append(_table(["mode", *(f"{k} silent error" for k in kinds), *(f"{k} review" for k in kinds)],
                        [[m, *(summary[k]["gate"][m]["silent_error_rate"] for k in kinds),
                          *(summary[k]["gate"][m]["review_rate"] for k in kinds)] for m in GATE_MODES]))
    return "\n\n".join(parts)


def _rag_tables(summary: dict) -> str:
    rows = []
    for mode, by_type in summary.items():
        for loai, m in by_type.items():
            if loai != "sweep":
                rows.append([mode, loai, m["n"], m.get("hit@1"), m.get("hit@3"), m.get("hit@5"), m.get("mrr"),
                             m.get("all@5"), m.get("refusal")])
    parts = [_table(["mode", "loai", "n", "hit@1", "hit@3", "hit@5", "MRR", "all@5", "refusal"], rows)]
    sweep = summary.get("R3r_hybrid_rerank", {}).get("sweep")
    if sweep:
        parts.append(_table(["threshold", "in_scope_ok", "out_scope_refused"],
                            [[f"{r['threshold']:.1f}", r["in_scope_ok"], r["out_scope_refused"]] for r in sweep]))
    return "\n\n".join(parts)


def _sql_tables(summary: dict) -> str:
    return _table(["mode", "n", "routed to gen_sql", "EX (all)", "EX (routed)", "answer ok", "mean attempts", "errors",
                   "ms mean", "ms p95", "k", "pass^k", "pass@k", "agree", "EX agree", "EX disagree"],
                  [[m, v["n"], v["routed"], v["ex_acc"], v["ex_acc_routed"], v["answer_ok"], v["mean_attempts"],
                    json.dumps(v["errors"]), v["ms_mean"], v["ms_p95"], v["k"], v["pass_all_k"], v["pass_any_k"],
                    v["agree_rate"], v["ex_acc_agree"], v["ex_acc_disagree"]]
                   for m, v in summary.items()])


def _qa_tables(summary: dict) -> str:
    keys = ("n", "errors", "routed_rules", "rules_called", "mean_rule_calls", "retr_recall", "with_sources", "bad_sources",
            "cite_recall", "cite_precision", "grounded", "ok", "k", "pass_all_k", "pass_any_k", "judge_correct",
            "judge_wrong", "ms_mean", "ms_p95")
    return _table(["loai", *keys], [[g, *(v[k] for k in keys)] for g, v in summary.items()])


def _route_tables(summary: dict) -> str:
    return _table(["group/kind", "n", "ok", "to_gen_sql", "k", "pass^k", "intents"],
                  [[g, v["n"], v["ok"], v["to_gen_sql"], v["k"], v["pass_all_k"], json.dumps(v["intents"])]
                   for g, v in summary.items()])


def _e2e_tables(summary: dict) -> str:
    keys = ("n", "clean", "intent_ok", "task_success", "silent_error", "review_rate", "category_acc", "errors",
            "ms_mean", "ms_p95")
    return _table(["group", *keys], [[g, *(v[k] for k in keys)] for g, v in summary.items()])


def _appender(path: Path):
    """Write each record as soon as it finishes, so a run stopped midway keeps what it measured."""
    path.parent.mkdir(parents=True, exist_ok=True)

    def append(rec: dict) -> None:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return append


async def _run_sql(args) -> tuple[list[dict], str | None]:
    s = Settings()
    s.database_path, s.checkpoint_path = args.db, args.out_dir / "checkpoints_eval_sql.db"
    questions = [json.loads(l) for l in args.questions.read_text(encoding="utf-8").splitlines() if l.strip()]
    questions = questions[: args.limit] if args.limit else questions
    records, stopped = [], None
    partial = _appender(args.out_dir / f"sql-{datetime.now():%Y%m%d-%H%M}.partial.jsonl")
    async with open_session(s, ["ledger"]) as session:
        for mode in args.modes:
            for rep in range(args.repeats):
                def on_record(rec, rep=rep):
                    rec["rep"] = rep  # same dict as in `got`
                    partial(rec)
                got, stopped = await run_sql_eval(session, questions, args.db, date.today(), mode,
                                                  on_record=on_record)
                records += got
                if stopped:
                    return records, stopped
    return records, None


async def _run_qa(args) -> tuple[list[dict], str | None]:
    s = Settings()
    s.database_path, s.checkpoint_path = args.db, args.out_dir / "checkpoints_eval_qa.db"
    questions = [json.loads(l) for f in args.questions for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    questions = questions[: args.limit] if args.limit else questions
    records = []
    partial = _appender(args.out_dir / f"qa-{datetime.now():%Y%m%d-%H%M}.partial.jsonl")
    async with open_session(s, ["ledger", "regulation"]) as session:
        for rep in range(args.repeats):
            def on_record(rec, rep=rep):
                rec["rep"] = rep
                partial(rec)
            got, stopped = await run_answer_eval(session, questions, on_record=on_record)
            records += got
            if stopped:
                return records, stopped
    return records, None


async def _judge(args) -> int:
    from langchain_openai import ChatOpenAI

    from eval.judge import Verdict, article_texts, judge_records
    from servers.regulation import _corpus

    s = Settings()
    model = s.judge_model or s.llm_model
    llm = ChatOpenAI(base_url=s.llm_base_url, api_key=s.llm_api_key, model=model, temperature=0,
                     name="judge-answer").with_structured_output(Verdict, method="function_calling")
    texts = article_texts(_corpus(s)["docs"])
    questions = [json.loads(l) for f in args.questions for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    for f in args.judge:
        doc = json.loads(f.read_text(encoding="utf-8"))
        records, stopped = await judge_records(doc["records"], questions, llm, texts)
        summary = {**summarize_answers(records), "stopped": stopped}
        out = f.with_name(f.stem.removesuffix(".judged") + ".judged.json")
        out.write_text(json.dumps({**doc, "judge_model": model, "summary": summary, "records": records},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        skipped = sum(r.get("reply") is not None and not r.get("judge_verdict") for r in records)
        print(f"{f}\n{_qa_tables({k: v for k, v in summary.items() if k != 'stopped'})}\n"
              f"not judged: {skipped} (unknown id, no reference text or an error; give --questions for its set)\n"
              f"wrote {out}\n")
        if stopped:
            print(f"STOPPED EARLY: {stopped}; run --judge {out} to finish")
            return 1
    return 0


async def _run_route(args) -> tuple[list[dict], str | None]:
    s = Settings()
    s.database_path, s.checkpoint_path = args.db, args.out_dir / "checkpoints_eval_route.db"
    questions = [json.loads(l) for f in args.questions for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    records = []
    partial = _appender(args.out_dir / f"route-{datetime.now():%Y%m%d-%H%M}.partial.jsonl")
    async with open_session(s, ["ledger"]) as session:
        for rep in range(args.repeats):
            def on_record(rec, rep=rep):
                rec["rep"] = rep
                partial(rec)
            got, stopped = await run_route_eval(session.brain, questions, on_record=on_record)
            records += got
            if stopped:
                return records, stopped
    return records, None


async def _run_e2e(args) -> tuple[list[dict], str | None, Path]:
    run_dir = args.out_dir / f"e2e-{datetime.now():%Y%m%d-%H%M}"
    run_dir.mkdir(parents=True, exist_ok=True)
    s = Settings()
    s.database_path, s.checkpoint_path = run_dir / "ledger.db", run_dir / "checkpoints.db"
    s.files_dir, s.file_store, s.shop_tax_id = run_dir / "files", "local", SHOP_TAX_ID
    samples = build_samples(args.src, args.n_xml, args.n_pdf)
    async with open_session(s, ["invoice", "ledger"]) as session:
        records, stopped = await run_e2e(session, samples, s.database_path, date.today(),
                                         on_record=_appender(run_dir / "records.partial.jsonl"))
    return records, stopped, run_dir


def _sql_modes(value: str) -> list[str]:
    modes = [m.strip() for m in value.split(",") if m.strip()]
    if not modes or any(m not in SQL_MODES for m in modes):
        raise argparse.ArgumentTypeError(f"choose from {', '.join(SQL_MODES)}")
    return modes


LLM_SUBS = frozenset({"sql", "e2e", "qa", "route"})  # invoices --images uses a local VLM, not the LLM


def _write(out_dir: Path, sub: str, summary: dict, records: list[dict]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{sub}-{datetime.now():%Y%m%d-%H%M}.json"
    doc = {"uses_llm": sub in LLM_SUBS, "summary": summary, "records": records}
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def _modes(value: str) -> list[str]:
    modes = [m.strip() for m in value.split(",") if m.strip()]
    bad = [m for m in modes if m not in RANK_MODES]
    if bad or not modes:
        raise argparse.ArgumentTypeError(f"unknown mode(s) {bad}; choose from {', '.join(RANK_MODES)}")
    return modes


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m eval.run_eval", description="Offline eval, no LLM calls")
    p.add_argument("--out-dir", type=Path, default=Path("eval/results"))
    sub = p.add_subparsers(dest="sub", required=True)
    inv = sub.add_parser("invoices", help="extraction, A.4 rules, gate modes on synthetic invoices")
    inv.add_argument("--dir", type=Path, default=Path("data/synth_invoices"))
    inv.add_argument("--kinds", default="xml,pdf", help="comma list of xml, pdf")
    inv.add_argument("--images", action="store_true", help="also read jpg/ with the local VLM")
    inv.add_argument("--out-dir", type=Path, default=argparse.SUPPRESS)
    rag = sub.add_parser("rag", help="retrieval modes and threshold sweep")
    rag.add_argument("--questions", type=Path, default=Path("eval/regulation_questions.nd254.jsonl"))
    rag.add_argument("--modes", type=_modes, default=list(RANK_MODES))
    rag.add_argument("--k", type=int, default=5)
    rag.add_argument("--out-dir", type=Path, default=argparse.SUPPRESS)
    sq = sub.add_parser("sql", help="E3: free questions through the real agent (LLM)")
    sq.add_argument("--db", type=Path, default=Path("data/ledger_demo.db"))
    sq.add_argument("--questions", type=Path, default=Path("eval/sql_questions.jsonl"))
    sq.add_argument("--modes", type=_sql_modes, default=list(DEFAULT_SQL_MODES))
    sq.add_argument("--limit", type=int, default=None)
    sq.add_argument("--repeats", type=int, default=1, help="runs per question and mode, for pass^k")
    sq.add_argument("--out-dir", type=Path, default=argparse.SUPPRESS)
    qa = sub.add_parser("qa", help="answers to regulation questions through the real agent (LLM)")
    qa.add_argument("--db", type=Path, default=Path("data/ledger_demo.db"))
    qa.add_argument("--questions", type=Path, nargs="+",
                    default=[Path("eval/regulation_questions.nd254.jsonl"), Path("eval/regulation_questions.nd254_b.jsonl")])
    qa.add_argument("--limit", type=int, default=None)
    qa.add_argument("--repeats", type=int, default=1, help="runs per question, for pass^k")
    qa.add_argument("--out-dir", type=Path, default=argparse.SUPPRESS)
    qa.add_argument("--rescore", type=Path, nargs="+", default=None,
                    help="score saved qa result files again (no LLM); writes <file>.rescored.json beside each")
    qa.add_argument("--judge", type=Path, nargs="+", default=None,
                    help="LLM judge on the answers in saved qa result files (JUDGE_MODEL, else OPENAI_MODEL); "
                         "writes <file>.judged.json beside each; a .judged.json given again is finished, not redone")
    ro = sub.add_parser("route", help="parse_intent routing on regulation and ledger questions (LLM)")
    ro.add_argument("--db", type=Path, default=Path("data/ledger_demo.db"))
    ro.add_argument("--questions", type=Path, nargs="+", default=[
        Path("eval/regulation_questions.nd254.jsonl"), Path("eval/regulation_questions.nd254_b.jsonl"),
        Path("eval/sql_questions.jsonl"), Path("eval/sql_questions.holdout.jsonl"),
        Path("eval/sql_questions.holdout2.jsonl")])
    ro.add_argument("--repeats", type=int, default=1, help="runs per question, for pass^k")
    ro.add_argument("--out-dir", type=Path, default=argparse.SUPPRESS)
    ee = sub.add_parser("e2e", help="posting turns through the real agent (LLM) on a temporary ledger")
    ee.add_argument("--src", type=Path, default=Path("data/synth_invoices"))
    ee.add_argument("--n-xml", type=int, default=50)
    ee.add_argument("--n-pdf", type=int, default=50)
    ee.add_argument("--out-dir", type=Path, default=argparse.SUPPRESS)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if args.sub == "invoices":
        kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
        reader = None
        if args.images:
            from servers.invoice import _reader

            kinds, reader = [*kinds, "jpg"], _reader()
        records = run_invoices(args.dir, kinds, reader)
        summary = summarize_invoices(records)
        print(_invoice_tables(summary))
    elif args.sub == "rag":
        questions = [json.loads(l) for l in args.questions.read_text(encoding="utf-8").splitlines() if l.strip()]
        records = run_rag(questions, args.modes, args.k)
        summary = summarize_rag(records)
        print(_rag_tables(summary))
    elif args.sub == "sql":
        if not args.db.exists():
            print(f"{args.db} not found; run: python -m scripts.seed_ledger", file=sys.stderr)
            return 2
        records, stopped = asyncio.run(_run_sql(args))
        summary = {**summarize_sql(records), "stopped": stopped}
        print(_sql_tables({k: v for k, v in summary.items() if k != "stopped"}))
    elif args.sub == "route":
        records, stopped = asyncio.run(_run_route(args))
        summary = {**summarize_route(records), "stopped": stopped}
        print(_route_tables({k: v for k, v in summary.items() if k != "stopped"}))
    elif args.sub == "qa" and args.rescore:
        questions = [json.loads(l) for f in args.questions for l in f.read_text(encoding="utf-8").splitlines()
                     if l.strip()]
        for f in args.rescore:
            doc = json.loads(f.read_text(encoding="utf-8"))
            records = rescore(doc["records"], questions)
            summary = summarize_answers(records)
            out = f.with_name(f.stem.removesuffix(".rescored") + ".rescored.json")
            out.write_text(json.dumps({**doc, "summary": summary, "records": records}, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            print(f"{f}\n{_qa_tables(summary)}\nwrote {out}\n")
        return 0
    elif args.sub == "qa" and args.judge:
        return asyncio.run(_judge(args))
    elif args.sub == "qa":
        if not args.db.exists():
            print(f"{args.db} not found; run: python -m scripts.seed_ledger", file=sys.stderr)
            return 2
        records, stopped = asyncio.run(_run_qa(args))
        summary = {**summarize_answers(records), "stopped": stopped}
        print(_qa_tables({k: v for k, v in summary.items() if k != "stopped"}))
    else:
        records, stopped, run_dir = asyncio.run(_run_e2e(args))
        summary = {**summarize_e2e(records), "stopped": stopped, "run_dir": str(run_dir)}
        print(_e2e_tables({k: v for k, v in summary.items() if k not in ("stopped", "run_dir")}))
    if isinstance(summary, dict) and summary.get("stopped"):
        print(f"\nSTOPPED EARLY: {summary['stopped']} (partial results kept)")
    print(f"\nwrote {_write(args.out_dir, args.sub, summary, records)}")
    return 1 if records and all(r.get("error") for r in records) else 0


if __name__ == "__main__":
    raise SystemExit(main())
