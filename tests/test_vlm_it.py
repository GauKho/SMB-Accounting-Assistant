"""Real local VLM on 10 synthetic invoice photos (spec 6). Runs only with RUN_VLM_IT=1 (GPU, model downloaded)."""

import io
import json
import os
import random
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("RUN_VLM_IT") != "1", reason="needs GPU and the downloaded VLM")

FIELDS = ("seller_tax_id", "invoice_symbol", "invoice_number", "subtotal", "vat_amount", "total_amount")


def _photo(pdf: Path, rng: random.Random) -> bytes:
    import pypdfium2 as pdfium
    from PIL import ImageFilter

    im = pdfium.PdfDocument(str(pdf))[0].render(scale=150 / 72).to_pil().convert("RGB")
    im = im.rotate(rng.uniform(-2, 2), expand=True, fillcolor="white").filter(ImageFilter.GaussianBlur(0.6))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=70)
    return buf.getvalue()


def test_vlm_reads_synthetic_photos(tmp_path):
    from config import Settings
    from scripts.gen_invoices import main as gen
    from servers.invoice import extract_from_bytes
    from servers.vlm_reader import VlmReader

    gen(["--n", "10", "--out", str(tmp_path), "--seed", "7"])
    labels = {json.loads(line)["id"]: json.loads(line)["invoice"]
              for line in (tmp_path / "labels.jsonl").read_text(encoding="utf-8").splitlines()}
    settings, rng = Settings(_env_file=None), random.Random(7)
    reader = VlmReader(settings)
    ok = {f: 0 for f in (*FIELDS, "invoice_date")}
    times = []
    for pdf in sorted((tmp_path / "pdf").glob("*.pdf")):
        t = time.monotonic()
        got = extract_from_bytes(_photo(pdf, rng), settings, reader)["invoice"]
        times.append(time.monotonic() - t)
        truth = labels[pdf.stem]
        for f in ok:
            want, have = truth.get(f), got.get(f)
            if f == "invoice_number":
                want, have = str(want).lstrip("0"), str(have or "").lstrip("0")
            ok[f] += want == have
    avg = sum(times[1:]) / (len(times) - 1)
    print("VLM IT:", ok, f"{avg:.1f} s/ảnh")
    assert all(ok[f] >= 9 for f in FIELDS), ok
    assert ok["invoice_date"] >= 8, ok
    assert avg <= 20, avg
