"""run_eval CLI: Markdown tables on stdout, JSON results file, exit codes."""

from __future__ import annotations

import json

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
