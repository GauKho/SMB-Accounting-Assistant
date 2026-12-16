"""Offline eval (phase 4a), no LLM calls.

    python -m eval.run_eval invoices [--kinds xml,pdf] [--images]
    python -m eval.run_eval rag [--modes R1_bm25,R2_dense,R3_hybrid,R3r_hybrid_rerank]

Prints Markdown tables and writes eval/results/<sub>-<YYYYMMDD-HHMM>.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from eval.invoices import COMPARED_FIELDS, GATE_MODES, run_invoices, summarize_invoices
from eval.rag import RANK_MODES, run_rag, summarize_rag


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


def _write(out_dir: Path, sub: str, summary: dict, records: list[dict]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{sub}-{datetime.now():%Y%m%d-%H%M}.json"
    path.write_text(json.dumps({"summary": summary, "records": records}, ensure_ascii=False, indent=1), encoding="utf-8")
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
    else:
        questions = [json.loads(l) for l in args.questions.read_text(encoding="utf-8").splitlines() if l.strip()]
        records = run_rag(questions, args.modes, args.k)
        summary = summarize_rag(records)
        print(_rag_tables(summary))
    print(f"\nwrote {_write(args.out_dir, args.sub, summary, records)}")
    return 1 if records and all(r.get("error") for r in records) else 0


if __name__ == "__main__":
    raise SystemExit(main())
