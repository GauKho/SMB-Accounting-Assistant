import asyncio
import json
import os
import re
import subprocess
import sys
import types
from pathlib import Path


def test_phase1_question_set_has_23_questions():
    repo = Path(__file__).resolve().parents[1]
    rows = [json.loads(line) for line in (repo / "eval/regulation_questions.phase1.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 23
    assert [r['id'] for r in rows if r.get('expected_amended')] == ['q21', 'q22', 'q23']
    assert sum(1 for r in rows if r.get("out_of_scope")) >= 2
    assert all("question" in r for r in rows)



def test_phase1_question_set_is_valid_vietnamese_utf8():
    repo = Path(__file__).resolve().parents[1]
    raw = (repo / "eval/regulation_questions.phase1.jsonl").read_bytes().decode("utf-8")
    assert raw
    assert "\ufffd" not in raw
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    assert all(not re.search(r"\w\?\w", row["question"]) for row in rows)
    assert any("Thời" in row["question"] or "hóa đơn" in row["question"].lower() for row in rows)


def test_compare_ocr_emits_spec_fields_extracted_and_error(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    images_dir = tmp_path / "images"
    images_dir.mkdir()
    (images_dir / "sample.png").write_bytes(b"not a real image but adapter ignores it")

    adapter = tmp_path / "adapter.py"
    adapter.write_text("print('OCR text')\n", encoding="utf-8")

    adapter_cmd = f'"{sys.executable}" "{adapter}" "{{image}}"'
    out_path = tmp_path / "ocr.jsonl"
    proc = subprocess.run(
        [
            sys.executable,
            "scripts/compare_ocr.py",
            "--images-dir",
            str(images_dir),
            "--pipeline",
            "A",
            "--adapter",
            adapter_cmd,
            "--out",
            str(out_path),
        ],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    records = [json.loads(line) for line in out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    image_records = [r for r in records if "image" in r and "summary" not in r]
    assert len(image_records) == 1
    record = image_records[0]
    assert record["extracted"] == "OCR text"
    assert "error" in record
    assert record["error"] is None


def test_measure_wer_missing_data_fails_clearly():
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run([sys.executable, "scripts/measure_wer.py", "--data-dir", "Z:/missing"], cwd=repo, capture_output=True, text=True)
    assert proc.returncode != 0
    assert "missing" in (proc.stderr + proc.stdout).lower()


def test_compare_ocr_missing_images_dir_fails_clearly():
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, "scripts/compare_ocr.py", "--images-dir", "Z:/missing", "--pipeline", "A", "--adapter", "echo {image}"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "missing" in (proc.stderr + proc.stdout).lower()


def test_check_rag_missing_questions_fails_clearly():
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, "scripts/check_rag.py", "--questions", "Z:/missing.jsonl"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "missing" in (proc.stderr + proc.stdout).lower()


def test_scripts_help_exit_zero():
    repo = Path(__file__).resolve().parents[1]
    for script in ["scripts/measure_wer.py", "scripts/compare_ocr.py", "scripts/check_rag.py"]:
        proc = subprocess.run(
            [sys.executable, script, "--help"],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"{script} --help failed: {proc.stderr}"
        assert "usage:" in proc.stdout.lower(), f"{script} --help missing usage: {proc.stdout}"


def test_compare_ocr_records_launch_failure_and_continues(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    images_dir = tmp_path / "images"
    images_dir.mkdir()
    (images_dir / "a.png").write_bytes(b"a")
    (images_dir / "b.png").write_bytes(b"b")

    adapter_config = tmp_path / "missing_adapter.json"
    adapter_config.write_text(
        json.dumps({"argv": ["Z:/definitely_missing_adapter.exe", "{image}"]}),
        encoding="utf-8",
    )
    out_path = tmp_path / "ocr.jsonl"
    proc = subprocess.run(
        [
            sys.executable,
            "scripts/compare_ocr.py",
            "--images-dir",
            str(images_dir),
            "--pipeline",
            "A",
            "--adapter",
            str(adapter_config),
            "--out",
            str(out_path),
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    # The run should not crash; per-image launch failures should be recorded.
    assert proc.returncode in (0, 1), proc.stderr
    assert out_path.exists(), proc.stderr
    records = [json.loads(line) for line in out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    image_records = [r for r in records if "image" in r and "summary" not in r]
    assert len(image_records) == 2
    for record in image_records:
        assert {"image", "pipeline", "extracted", "error"}.issubset(record.keys())
        assert record["extracted"] == ""
        assert record["error"]





def test_compare_ocr_json_command_does_not_require_image(tmp_path, monkeypatch):
    import argparse

    from scripts import compare_ocr

    images_dir = tmp_path / "images"
    images_dir.mkdir()
    (images_dir / "sample.png").write_bytes(b"x")
    adapter_config = tmp_path / "adapter.json"
    adapter_config.write_text(json.dumps({"command": "fake-adapter"}), encoding="utf-8")

    def fake_run(argv, shell=False, capture_output=False, text=False, encoding=None, errors=None):
        return subprocess.CompletedProcess(argv, 0, stdout="OK", stderr="")

    monkeypatch.setattr(compare_ocr.subprocess, "run", fake_run)
    result = compare_ocr.run(
        argparse.Namespace(
            images_dir=str(images_dir),
            pipeline="A",
            adapter=str(adapter_config),
            out=None,
            limit=None,
        )
    )
    assert result == 0


def test_compare_ocr_result_processing_failure_is_per_image(tmp_path, monkeypatch):
    import argparse

    from scripts import compare_ocr

    images_dir = tmp_path / "images"
    images_dir.mkdir()
    (images_dir / "a.png").write_bytes(b"a")
    (images_dir / "b_processing.png").write_bytes(b"b")
    (images_dir / "c.png").write_bytes(b"c")

    adapter_config = tmp_path / "adapter.json"
    adapter_config.write_text(json.dumps({"argv": ["fake-adapter", "{image}"]}), encoding="utf-8")

    def fake_run(argv, shell=False, capture_output=False, text=False, encoding=None, errors=None):
        name = Path(argv[-1]).name
        if name == "b_processing.png":
            return subprocess.CompletedProcess(argv, 0, stdout=None, stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="OK", stderr="")

    monkeypatch.setattr(compare_ocr.subprocess, "run", fake_run)
    out_path = tmp_path / "processing.jsonl"
    result = compare_ocr.run(
        argparse.Namespace(
            images_dir=str(images_dir),
            pipeline="B",
            adapter=str(adapter_config),
            out=str(out_path),
            limit=None,
        )
    )

    assert result == 0
    records = [json.loads(line) for line in out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    image_records = [r for r in records if "image" in r and "summary" not in r]
    assert len(image_records) == 3
    by_name = {Path(r["image"]).name: r for r in image_records}
    assert by_name["a.png"]["extracted"] == "OK"
    assert by_name["c.png"]["extracted"] == "OK"
    failed = by_name["b_processing.png"]
    assert failed["extracted"] == ""
    assert failed["error"]
    assert failed["status"] == "error"
    assert failed["stdout"] == ""
    assert failed["stderr"] == ""
    assert {"image", "pipeline", "extracted", "error"}.issubset(failed.keys())



def test_compare_ocr_error_rendering_failure_is_per_image(tmp_path, monkeypatch):
    import argparse

    from scripts import compare_ocr

    class BadStripError(Exception):
        def __str__(self):
            raise RuntimeError("error-string failed")

    class BadStr(str):
        def strip(self, *args, **kwargs):
            raise BadStripError("strip failed")

    images_dir = tmp_path / "images"
    images_dir.mkdir()
    (images_dir / "a.png").write_bytes(b"a")
    (images_dir / "b.png").write_bytes(b"b")
    (images_dir / "c.png").write_bytes(b"c")

    adapter_config = tmp_path / "adapter.json"
    adapter_config.write_text(json.dumps({"argv": ["fake-adapter", "{image}"]}), encoding="utf-8")

    def fake_run(argv, shell=False, capture_output=False, text=False, encoding=None, errors=None):
        name = Path(argv[-1]).name
        if name == "b.png":
            return subprocess.CompletedProcess(argv, 0, stdout=BadStr("x"), stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="OK", stderr="")

    monkeypatch.setattr(compare_ocr.subprocess, "run", fake_run)
    out_path = tmp_path / "error_rendering.jsonl"
    result = compare_ocr.run(
        argparse.Namespace(
            images_dir=str(images_dir),
            pipeline="A",
            adapter=str(adapter_config),
            out=str(out_path),
            limit=None,
        )
    )

    assert result == 0
    records = [json.loads(line) for line in out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    image_records = [r for r in records if "image" in r and "summary" not in r]
    by_name = {Path(r["image"]).name: r for r in image_records}
    assert len(image_records) == 3
    assert by_name["a.png"]["extracted"] == "OK"
    assert by_name["c.png"]["extracted"] == "OK"
    failed = by_name["b.png"]
    assert failed["extracted"] == ""
    assert failed["error"]
    assert failed["status"] == "error"


def test_compare_ocr_mixed_results_emit_one_record_per_image(tmp_path, monkeypatch):
    import argparse

    from scripts import compare_ocr

    images_dir = tmp_path / "images"
    images_dir.mkdir()
    (images_dir / "a_ok.png").write_bytes(b"a")
    (images_dir / "b_nonzero.png").write_bytes(b"b")
    (images_dir / "c_launch.png").write_bytes(b"c")

    adapter_config = tmp_path / "adapter.json"
    adapter_config.write_text(
        json.dumps({"argv": ["fake-adapter", "{image}"]}),
        encoding="utf-8",
    )

    def fake_run(argv, shell=False, capture_output=False, text=False, encoding=None, errors=None):
        name = Path(argv[-1]).name
        if name == "a_ok.png":
            return subprocess.CompletedProcess(argv, 0, stdout="Hóa đơn hợp lệ", stderr="")
        if name == "b_nonzero.png":
            return subprocess.CompletedProcess(argv, 3, stdout="", stderr="lỗi ảnh b")
        raise FileNotFoundError("adapter launch failed for c")

    monkeypatch.setattr(compare_ocr.subprocess, "run", fake_run)
    out_path = tmp_path / "mixed.jsonl"
    result = compare_ocr.run(
        argparse.Namespace(
            images_dir=str(images_dir),
            pipeline="A",
            adapter=str(adapter_config),
            out=str(out_path),
            limit=None,
        )
    )

    assert result == 0
    records = [json.loads(line) for line in out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    image_records = [r for r in records if "image" in r and "summary" not in r]
    assert len(image_records) == 3
    by_name = {Path(r["image"]).name: r for r in image_records}
    assert len(by_name) == 3
    for record in image_records:
        assert {"image", "pipeline", "extracted", "error"}.issubset(record.keys())
    assert by_name["a_ok.png"]["extracted"] == "Hóa đơn hợp lệ"
    assert by_name["a_ok.png"]["error"] is None
    assert by_name["b_nonzero.png"]["extracted"] == ""
    assert by_name["b_nonzero.png"]["error"] == "lỗi ảnh b"
    assert by_name["c_launch.png"]["extracted"] == ""
    assert by_name["c_launch.png"]["error"]


def test_compare_ocr_unicode_console_does_not_block_output(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    images_dir = tmp_path / "images"
    images_dir.mkdir()
    (images_dir / "sample.png").write_bytes(b"x")

    adapter = tmp_path / "adapter.py"
    adapter.write_text(
        "import sys\nsys.stdout.buffer.write('Hóa đơn điện tử'.encode('utf-8'))\n",
        encoding="utf-8",
    )
    adapter_cmd = f'"{sys.executable}" "{adapter}" "{{image}}"'
    out_path = tmp_path / "ocr.jsonl"

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "ascii"
    proc = subprocess.run(
        [
            sys.executable,
            "scripts/compare_ocr.py",
            "--images-dir",
            str(images_dir),
            "--pipeline",
            "A",
            "--adapter",
            adapter_cmd,
            "--out",
            str(out_path),
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stderr
    records = [json.loads(line) for line in out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    image_records = [r for r in records if "image" in r and "summary" not in r]
    assert image_records[0]["extracted"] == "Hóa đơn điện tử"


def test_check_rag_unicode_console_does_not_block_output():
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "ascii"
    code = """\
from scripts import check_rag
check_rag._print_record({
    "index": 1,
    "question": "Hóa đơn điện tử là gì?",
    "status": "ok",
    "result_count": 1,
    "results": [],
})
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stderr
    assert "UnicodeEncodeError" not in proc.stderr + proc.stdout


def test_check_rag_normalizes_fastmcp_text_blocks_and_artifact():
    from scripts import check_rag

    hit1 = {
        "source": "ND123_2020",
        "van_ban": "Nghị định 123/2020/NĐ-CP",
        "dieu": "1",
        "khoan": "1",
        "chunk_id": "ND123_2020:1:1",
        "text": "Hóa đơn điện tử",
        "score": 0.9,
    }
    hit2 = {**hit1, "chunk_id": "ND123_2020:1:2", "khoan": "2", "score": 0.8}

    content_blocks = [
        {"type": "text", "text": json.dumps(hit1, ensure_ascii=False), "id": "1"},
        {"type": "text", "text": json.dumps(hit2, ensure_ascii=False), "id": "2"},
    ]
    normalized = check_rag._normalize_results(content_blocks)
    assert normalized == [hit1, hit2]

    artifact_result = types.SimpleNamespace(
        content=[{"type": "text", "text": json.dumps(hit1), "id": "3"}],
        artifact={"structured_content": {"result": [hit1, hit2]}},
    )
    normalized_artifact = check_rag._normalize_results(artifact_result)
    assert normalized_artifact == [hit1, hit2]


def test_check_rag_mcp_real_fastmcp_list_dict(tmp_path, monkeypatch):
    repo = Path(__file__).resolve().parents[1]
    server = tmp_path / "fastmcp_server.py"
    server.write_text(
        """from mcp.server.fastmcp import FastMCP

mcp = FastMCP("test-regulation")

@mcp.tool()
def search_rules(query: str, top_k: int = 5) -> list[dict]:
    return [
        {
            "source": "ND123_2020",
            "van_ban": "Nghị định 123/2020/NĐ-CP",
            "dieu": "1",
            "khoan": "1",
            "chunk_id": "ND123_2020:1:1",
            "text": "Hóa đơn điện tử",
            "score": 0.91,
        },
        {
            "source": "ND123_2020",
            "van_ban": "Nghị định 123/2020/NĐ-CP",
            "dieu": "1",
            "khoan": "2",
            "chunk_id": "ND123_2020:1:2",
            "text": "Thời điểm lập hóa đơn",
            "score": 0.82,
        },
    ][:top_k]

if __name__ == "__main__":
    mcp.run()
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("REGULATION_MCP_COMMAND", sys.executable)
    monkeypatch.setenv("REGULATION_MCP_ARGS", str(server))
    monkeypatch.setenv("PYTHONPATH", str(repo) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    monkeypatch.setenv("PYTHONIOENCODING", "ascii")

    from scripts import check_rag

    records = asyncio.run(check_rag._run_mcp_async([{"question": "Hỏi hóa đơn"}], top_k=2, limit=None))
    assert len(records) == 1
    record = records[0]
    assert record["status"] == "ok", record
    assert record["result_count"] == 2, record
    results = record["results"]
    by_chunk_id = {r["chunk_id"]: r for r in results}
    assert set(by_chunk_id) == {"ND123_2020:1:1", "ND123_2020:1:2"}
    first = by_chunk_id["ND123_2020:1:1"]
    assert first["score"] == 0.91
    assert first["source"] == "ND123_2020"
    assert first["text"] == "Hóa đơn điện tử"



def test_check_rag_mcp_content_shapes_and_direct_mcp_parity():
    from scripts import check_rag

    hit1 = {
        "source": "ND123_2020",
        "van_ban": "Nghị định 123/2020/NĐ-CP",
        "dieu": "1",
        "khoan": "1",
        "chunk_id": "ND123_2020:1:1",
        "text": "Hóa đơn điện tử",
        "score": 0.9,
    }
    hit2 = {**hit1, "chunk_id": "ND123_2020:1:2", "khoan": "2", "score": 0.8}
    expected = [hit1, hit2]

    direct = check_rag._normalize_results(expected)
    one_object_per_hit = check_rag._normalize_results(
        [
            {"type": "text", "text": json.dumps(hit1, ensure_ascii=False)},
            {"type": "text", "text": json.dumps(hit2, ensure_ascii=False)},
        ]
    )
    one_list_per_hit = check_rag._normalize_results(
        [{"type": "text", "text": json.dumps(expected, ensure_ascii=False)}]
    )
    artifact = types.SimpleNamespace(
        content=[{"type": "text", "text": "not needed when artifact is present"}],
        artifact={"structured_content": {"result": expected}},
    )
    tool_message = types.SimpleNamespace(
        content=[
            {"type": "text", "text": json.dumps(hit1, ensure_ascii=False)},
            {"type": "text", "text": json.dumps(hit2, ensure_ascii=False)},
        ],
        artifact=None,
    )

    assert direct == expected
    assert one_object_per_hit == expected
    assert one_list_per_hit == expected
    assert check_rag._normalize_results(artifact) == expected
    assert check_rag._normalize_results(tool_message) == expected
    assert one_object_per_hit == direct
    assert one_list_per_hit == direct


def test_check_rag_valid_hit_containing_no_result_is_not_misclassified():
    from scripts import check_rag

    hit = {
        "source": "ND123_2020",
        "van_ban": "Nghị định 123/2020/NĐ-CP",
        "dieu": "1",
        "khoan": "1",
        "chunk_id": "ND123_2020:1:1",
        "text": "Says NO_RESULT inside otherwise valid regulation text",
        "score": 0.9,
    }
    direct = check_rag._normalize_results([hit])
    mcp = check_rag._normalize_results(
        [{"type": "text", "text": json.dumps(hit, ensure_ascii=False), "id": "x"}]
    )
    assert direct == [hit]
    assert mcp == direct


def test_check_rag_mcp_conversion_failure_has_error_and_raw_content(monkeypatch):
    from scripts import check_rag

    raw_content = [{"type": "text", "text": "{not-json", "id": "x"}]

    def fake_search(query, top_k=5):
        return raw_content

    monkeypatch.setattr(check_rag, "_resolve_search_rules", lambda: fake_search)
    records = check_rag._run_direct([{"question": "Hỏi hóa đơn"}], top_k=5, limit=None)
    record = records[0]
    assert record["status"] == "error"
    assert record["result_count"] == 0
    assert record["results"] == []
    assert record["error"]
    assert record["raw_content"] == raw_content


def test_check_rag_no_result_still_maps_to_no_result(monkeypatch):
    from scripts import check_rag

    def no_result(query, top_k=5):
        raise RuntimeError("NO_RESULT no matching regulation chunks")

    monkeypatch.setattr(check_rag, "_resolve_search_rules", lambda: no_result)
    records = check_rag._run_direct([{"question": "Ngoài phạm vi"}], top_k=5, limit=None)
    record = records[0]
    assert record["status"] == "no_result"
    assert record["result_count"] == 0
    assert record["results"] == []
    assert "NO_RESULT" in record["error"]


def test_ocr_runbook_documents_pipeline_shapes_and_powershell_quoting():
    repo = Path(__file__).resolve().parents[1]
    runbook = (repo / "notebooks/asr_ocr_compare.md").read_text(encoding="utf-8")

    assert "Pipeline A adapter" in runbook
    assert "Pipeline B adapter" in runbook
    assert "PaddleOCR/VietOCR" in runbook
    assert "VLM" in runbook
    assert "LLM JSON structuring" in runbook
    assert "OpenAI-compatible" in runbook
    assert "extracted" in runbook
    assert "error" in runbook
    # PowerShell uses backtick-quote, not backslash-quote.
    assert '--image \\"' not in runbook
    assert '`"' in runbook or "JSON `argv`" in runbook or "JSON argv" in runbook



def test_measure_wer_unicode_console_does_not_block_output():
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "ascii"
    code = """\
import json
from scripts.measure_wer import _echo
_echo(json.dumps({"note": "Hóa đơn điện tử"}, ensure_ascii=False))
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stderr
    assert "UnicodeEncodeError" not in proc.stderr + proc.stdout


def test_check_rag_summary_counts_hits_and_no_results():
    from scripts import check_rag

    recs = [
        {"expected_doc": "Nghị định 254/2026/NĐ-CP", "expected_dieu": "10", "out_of_scope": False, "status": "ok",
         "results": [{"van_ban": "Nghị định 254/2026/NĐ-CP", "dieu": "10"}]},
        {"expected_doc": "Thông tư 91/2026/TT-BTC", "expected_dieu": "Phụ lục I", "out_of_scope": False, "status": "ok",
         "results": [{"van_ban": "Thông tư 91/2026/TT-BTC", "dieu": "4"}]},
        {"out_of_scope": True, "status": "no_result", "results": []},
    ]
    s = check_rag._summarize(recs, questions_path=Path("q.jsonl"), mode="direct")
    assert (s["in_scope"], s["hit"], s["out_of_scope"], s["no_result_ok"]) == (2, 1, 1, 1)


def _nd254_rows():
    repo = Path(__file__).resolve().parents[1]
    path = repo / "eval/regulation_questions.nd254.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_nd254_question_set_shape():
    rows = _nd254_rows()
    docs = ("Nghị định 254/2026/NĐ-CP", "Thông tư 91/2026/TT-BTC")
    assert len(rows) == 57 and len({r["id"] for r in rows}) == 57
    assert sum(r["out_of_scope"] for r in rows) == 8
    for r in rows:
        assert not re.search(r"\d+/20\d\d/(NĐ-CP|TT-BTC)|Nghị định \d|Thông tư \d", r["question"]), r["id"]
        assert r["loai"] == ("d" if r["out_of_scope"] else r["loai"]) and r["loai"] in ("a", "b", "d"), r["id"]
        if not r["out_of_scope"]:
            assert r["expected_doc"] in docs and r["expected_dieu"]
        if r["loai"] == "b":
            assert r["also_expected"] and all(e["doc"] in docs and e["dieu"] for e in r["also_expected"]), r["id"]


def test_nd254_questions_point_at_real_chunks():
    import pytest

    repo = Path(__file__).resolve().parents[1]
    docs = {
        "Nghị định 254/2026/NĐ-CP": repo / "data/regulations/254_2026_ND-CP_713085.docx",
        "Thông tư 91/2026/TT-BTC": repo / "data/regulations/91_2026_TT-BTC_699151.docx",
    }
    if not all(p.exists() for p in docs.values()):
        pytest.skip("regulation sources not present (data/ is not in git)")
    from core.rag import split_dieu_khoan
    from ingest import read_source_text

    have = {(vb, c["dieu"]) for vb, p in docs.items()
            for c in split_dieu_khoan(read_source_text(p), source=p.stem, van_ban=vb, max_chars=1500)}
    wanted = [(r["id"], d, i) for r in _nd254_rows() if not r["out_of_scope"]
              for d, i in [(r["expected_doc"], r["expected_dieu"])] + [(e["doc"], e["dieu"]) for e in r.get("also_expected", [])]]
    missing = [w for w in wanted if (w[1], w[2]) not in have]
    assert missing == []


def test_holdout_questions_point_at_real_chunks():
    import pytest

    repo = Path(__file__).resolve().parents[1]
    rows = [json.loads(line) for line in (repo / "eval/regulation_questions.holdout.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()]
    assert len({r["id"] for r in rows}) == len(rows)
    assert {r["loai"] for r in rows} == {"a", "b", "ngay", "d"}
    assert all(r["out_of_scope"] == (r["loai"] == "d") for r in rows)
    assert all(len(r.get("also_expected", [])) == 1 for r in rows if r["loai"] == "b")
    sources = sorted((repo / "data/regulations").glob("*.docx"))
    if not sources:
        pytest.skip("regulation sources not present (data/ is not in git)")
    from core.rag import split_dieu_khoan
    from ingest import derive_source_and_van_ban, read_source_text

    have = set()
    for p in sources:
        text = read_source_text(p)
        vb = derive_source_and_van_ban(p, text)[1]
        have |= {(vb, c["dieu"]) for c in split_dieu_khoan(text, source=p.stem, van_ban=vb, max_chars=1500)}
    wanted = [(r["id"], d, i) for r in rows if not r["out_of_scope"]
              for d, i in [(r["expected_doc"], r["expected_dieu"])] + [(e["doc"], e["dieu"]) for e in r.get("also_expected", [])]]
    assert [w for w in wanted if (w[1], w[2]) not in have] == []
