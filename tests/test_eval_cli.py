"""run_eval CLI: Markdown tables on stdout, JSON results file, exit codes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import eval.run_eval as cli

REC_OK = {"id": "INV-1", "source": "xml", "fault": "ok", "error": None,
          "fields": {f: True for f in cli.COMPARED_FIELDS}, "rules_expected": [], "rules_got": [],
          "decisions": {"G0_no_hitl": "auto", "G2_rules": "auto", "G_default": "auto"}, "wrong": False}


def test_invoices_writes_json_and_table(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "run_invoices", lambda root, kinds, reader=None: [REC_OK])
    assert cli.main(["invoices", "--out-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "| field |" in out and "| mode |" in out
    files = list(tmp_path.glob("invoices-*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert data["records"] == [REC_OK] and data["summary"]["xml"]["n"] == 1
    assert data["uses_llm"] is False


def test_rag_writes_tables(monkeypatch, tmp_path, capsys):
    rec = {"id": "q1", "loai": "a", "mode": "R3r_hybrid_rerank", "rank": 1, "all_found_at": 1,
           "hit_rerank": 0.9, "top_rerank": 0.9, "top": []}
    monkeypatch.setattr(cli, "run_rag", lambda questions, modes, k=5: [rec])
    q = tmp_path / "q.jsonl"
    q.write_text(json.dumps({"id": "q1", "question": "x", "loai": "a"}) + "\n", encoding="utf-8")
    assert cli.main(["rag", "--questions", str(q), "--out-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "| mode |" in out and "| threshold |" in out
    assert len(list(tmp_path.glob("rag-*.json"))) == 1


def test_rag_unknown_mode_exits_2(tmp_path):
    with pytest.raises(SystemExit) as exc:
        cli.main(["rag", "--modes", "R9_magic", "--out-dir", str(tmp_path)])
    assert exc.value.code == 2


def test_all_errors_exit_1(monkeypatch, tmp_path):
    bad = {**REC_OK, "error": "MISSING_FILE", "fields": {f: False for f in cli.COMPARED_FIELDS},
           "decisions": {m: "reject" for m in REC_OK["decisions"]}, "wrong": True}
    monkeypatch.setattr(cli, "run_invoices", lambda root, kinds, reader=None: [bad])
    assert cli.main(["invoices", "--out-dir", str(tmp_path)]) == 1


class _Ctx:
    def __init__(self, settings, servers):
        self.settings, self.servers = settings, servers

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def test_sql_subcommand_modes(monkeypatch, tmp_path, capsys):
    db = tmp_path / "demo.db"
    db.write_bytes(b"")
    seen = []

    async def fake_run(session, questions, db_, today, mode, on_record=None):
        seen.append(mode)
        return [{"id": "s1", "kind": "k", "mode": mode, "routed": True, "intent": "truy_van_tu_do", "attempts": 1,
                 "sql": "SELECT 1", "error_code": None, "match": True, "ms": 5, "reply": "1"}], None

    monkeypatch.setattr(cli, "open_session", lambda settings, servers: _Ctx(settings, servers))
    monkeypatch.setattr(cli, "run_sql_eval", fake_run)
    q = tmp_path / "q.jsonl"
    q.write_text(json.dumps({"id": "s1", "question": "?", "expected_sql": "SELECT 1", "ordered": False}) + "\n",
                 encoding="utf-8")
    code = cli.main(["sql", "--db", str(db), "--questions", str(q), "--out-dir", str(tmp_path)])
    assert code == 0 and seen == ["S0_no_retry", "S1_retry"]
    seen.clear()
    assert cli.main(["sql", "--db", str(db), "--questions", str(q), "--out-dir", str(tmp_path), "--modes", "S1_retry",
                     "--repeats", "3"]) == 0
    assert seen == ["S1_retry"] * 3
    assert "| mode |" in capsys.readouterr().out
    assert len(list(tmp_path.glob("sql-*.json"))) == 1


def test_e2e_uses_temp_ledger(monkeypatch, tmp_path):
    captured = {}

    def fake_open(settings, servers):
        captured["s"], captured["servers"] = settings, servers
        return _Ctx(settings, servers)

    async def fake_run(session, samples, db, today, on_record=None):
        captured["db"] = db
        return [], None

    monkeypatch.setattr(cli, "open_session", fake_open)
    monkeypatch.setattr(cli, "build_samples", lambda root, n_xml, n_pdf: [])
    monkeypatch.setattr(cli, "run_e2e", fake_run)
    cli.main(["e2e", "--out-dir", str(tmp_path)])
    s = captured["s"]
    assert Path(s.database_path).resolve().is_relative_to(tmp_path.resolve())
    assert Path(s.files_dir).resolve().is_relative_to(tmp_path.resolve())
    assert captured["db"] == s.database_path and captured["servers"] == ["invoice", "ledger"]
    assert s.shop_tax_id == "9900000001"


def test_qa_defaults_to_both_regulation_question_files():
    from eval.run_eval import build_parser

    args = build_parser().parse_args(["qa", "--repeats", "3"])
    assert [p.name for p in args.questions] == ["regulation_questions.nd254.jsonl", "regulation_questions.nd254_b.jsonl"]
    assert args.repeats == 3 and all(p.exists() for p in args.questions)
