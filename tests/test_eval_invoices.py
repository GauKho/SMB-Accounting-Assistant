"""Offline invoice eval: extraction vs labels, A.4 rules vs expected_failed, gate modes."""

from __future__ import annotations

import io
from datetime import date, timedelta
from pathlib import Path

import pytest

from eval.invoices import COMPARED_FIELDS, eval_invoice, run_invoices, summarize_invoices
from scripts.gen_invoices import FONT_DIR, generate

pytestmark = pytest.mark.skipif(not (FONT_DIR / "arial.ttf").exists(), reason="needs Arial fonts")


@pytest.fixture(scope="module")
def synth(tmp_path_factory) -> tuple[Path, list[dict]]:
    root = tmp_path_factory.mktemp("synth")
    labels = generate(12, root, seed=3, today=date(2026, 12, 13), bilingual_share=0.3, font_dir=FONT_DIR)
    return root, labels


def test_xml_extraction_matches_labels(synth):
    root, labels = synth
    records = run_invoices(root, ["xml"])
    assert len(records) == len(labels)
    for r in records:
        assert r["error"] is None, r["id"]
        assert set(r["fields"]) == set(COMPARED_FIELDS)
        assert all(r["fields"].values()), (r["id"], r["fields"])


def test_rules_match_expected_failed(synth):
    root, labels = synth
    expected = {l["id"]: l["expected_failed"] for l in labels}
    for r in run_invoices(root, ["xml"]):
        assert sorted(r["rules_got"]) == expected[r["id"]], r["id"]


def test_reference_date_is_generated_on(synth):
    root, labels = synth
    label = dict(next(l for l in labels if l["fault"] == "ok"))
    path = root / "xml" / f"{label['id']}.xml"
    assert "DATE_RANGE" not in eval_invoice(label, path)["rules_got"]
    inv_date = date.fromisoformat(label["invoice"]["invoice_date"])
    label["generated_on"] = (inv_date + timedelta(days=1000)).isoformat()  # far past max age
    assert "DATE_RANGE" in eval_invoice(label, path)["rules_got"]


def test_g0_silent_errors_equal_faulty_share(synth):
    root, labels = synth
    summary = summarize_invoices(run_invoices(root, ["xml"]))["xml"]
    faulty = sum(l["fault"] != "ok" for l in labels) / len(labels)
    assert faulty > 0
    assert summary["gate"]["G0_no_hitl"]["silent_error_rate"] == pytest.approx(faulty)
    assert summary["gate"]["G2_rules"]["silent_error_rate"] == 0
    assert summary["gate"]["G_default"]["silent_error_rate"] == 0


def test_rule_precision_recall_on_xml(synth):
    root, _ = synth
    rules = summarize_invoices(run_invoices(root, ["xml"]))["xml"]["rules"]
    assert rules, "at least one rule fired"
    for code, m in rules.items():
        assert m["precision"] == 1.0 and m["recall"] == 1.0, code


def test_missing_file_recorded(synth, tmp_path):
    root, labels = synth
    copy = tmp_path / "copy"
    (copy / "xml").mkdir(parents=True)
    for l in labels[1:]:
        (copy / "xml" / f"{l['id']}.xml").write_bytes((root / "xml" / f"{l['id']}.xml").read_bytes())
    (copy / "labels.jsonl").write_text((root / "labels.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
    records = run_invoices(copy, ["xml"])
    missing = [r for r in records if r["id"] == labels[0]["id"]]
    assert len(records) == len(labels)
    assert missing[0]["error"] == "MISSING_FILE"
    assert set(missing[0]["decisions"].values()) == {"reject"}
    assert missing[0]["wrong"] is True


def test_pdf_without_text_needs_vlm(synth, tmp_path):
    from PIL import Image

    root, labels = synth
    path = tmp_path / "scan.pdf"
    buf = io.BytesIO()
    Image.new("RGB", (200, 280), "white").save(buf, format="PDF")
    path.write_bytes(buf.getvalue())
    record = eval_invoice(labels[0], path, reader=None)
    assert record["error"] == "VLM_NEEDED"
    assert set(record["decisions"].values()) == {"reject"}

