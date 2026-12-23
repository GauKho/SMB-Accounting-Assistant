"""Đo model đọc ảnh trên ảnh chụp giả lập từ PDF của bộ hóa đơn giả (GPU, không dùng LLM).

    python -m scripts.measure_vlm_photos --read    # đọc ảnh bằng VLM, lưu chữ model trả về (~16 s/ảnh)
    python -m scripts.measure_vlm_photos           # chấm lại từ chữ đã lưu, không cần GPU

Lưu chữ thô của model để chấm lại sau mỗi lần sửa parser mà không phải chạy GPU lại.
"""

from __future__ import annotations

import argparse
import io
import json
import random
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

from config import Settings
from core.accounting_rules import validate
from core.errors import DomainError
from core.vlm_invoice import VLM_PROMPT, parse_vlm_output
from scripts.gen_invoices import SHOP_TAX_ID

FIELDS = ("seller_name", "seller_tax_id", "buyer_name", "buyer_tax_id", "invoice_symbol", "invoice_number",
          "invoice_date", "subtotal", "vat_amount", "total_amount")
SETTINGS = Settings(_env_file=None, shop_tax_id=SHOP_TAX_ID)


def photo(pdf: Path, rng: random.Random) -> bytes:
    """Trang 1 của PDF thành ảnh chụp giả: 150 dpi, xoay ±2°, mờ nhẹ, JPEG q70."""
    import pypdfium2 as pdfium
    from PIL import ImageFilter

    im = pdfium.PdfDocument(str(pdf))[0].render(scale=150 / 72).to_pil().convert("RGB")
    im = im.rotate(rng.uniform(-2, 2), expand=True, fillcolor="white").filter(ImageFilter.GaussianBlur(0.6))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=70)
    return buf.getvalue()


def read_all(labels: list[dict], root: Path, raw_path: Path) -> None:
    from core.images import load_image
    from servers.vlm_reader import VlmReader

    done = {json.loads(l)["id"] for l in raw_path.read_text(encoding="utf-8").splitlines()} if raw_path.exists() else set()
    reader, rng = VlmReader(SETTINGS), random.Random(7)
    with raw_path.open("a", encoding="utf-8") as out:
        for i, label in enumerate(labels, 1):
            data = photo(root / "pdf" / f"{label['id']}.pdf", rng)  # luôn gọi để rng giống nhau khi chạy tiếp
            if label["id"] in done:
                continue
            t = time.monotonic()
            raw = reader.read(load_image(data), VLM_PROMPT)
            out.write(json.dumps({"id": label["id"], "raw": raw, "s": round(time.monotonic() - t, 1)}, ensure_ascii=False) + "\n")
            out.flush()
            print(f"{i}/{len(labels)} {label['id']} {time.monotonic() - t:.1f}s", flush=True)


def _same(got, want, field: str = "") -> bool:
    if got is None or want is None:
        return got == want
    if field.endswith("_name"):  # tên người bán in HOA trên hóa đơn; dấu vẫn phải đúng
        return " ".join(str(got).lower().split()) == " ".join(want.lower().split())
    if isinstance(want, str):
        return str(got).strip().lstrip("0") == want.strip().lstrip("0")
    return got == want


def score(labels: list[dict], raw_path: Path) -> dict:
    by_id = {l["id"]: l for l in labels}
    rows = [json.loads(l) for l in raw_path.read_text(encoding="utf-8").splitlines()]
    right, blank, wrong = Counter(), Counter(), Counter()
    errors, extra_rules, invoices_wrong, line_wrong = Counter(), Counter(), Counter(), 0
    for row in rows:
        label = by_id[row["id"]]
        try:
            inv = parse_vlm_output(row["raw"], "image", SHOP_TAX_ID)
        except DomainError as e:
            errors[e.code] += 1
            continue
        truth, wrong_here = label["invoice"], set()
        for f in FIELDS:
            got = getattr(inv, f)
            if got is None and truth.get(f) is not None:
                blank[f] += 1  # để trống: người duyệt thấy và điền
            elif _same(got, truth.get(f), f):
                right[f] += 1
            else:
                wrong[f] += 1  # sai mà không bị để trống: lọt qua mắt nếu người duyệt không đối chiếu
                wrong_here.add(f)
        want_amounts = [l["amount"] for l in truth["lines"]]
        if any(a is not None and a not in want_amounts for a in (l.amount for l in inv.lines)):
            line_wrong += 1
        invoices_wrong["any_field"] += bool(wrong_here)
        invoices_wrong["besides_names"] += bool(wrong_here - {"seller_name", "buyer_name"})
        today = date.fromisoformat(label["generated_on"])
        got_rules = {c.code for c in validate(inv, today=today, settings=SETTINGS) if c.failed}
        for code in got_rules - set(label["expected_failed"]):
            extra_rules[code] += 1  # lỗi luật không có thật, do đọc sai
    n = len(rows)
    return {"n": n, "errors": dict(errors), "invoices_with_silent_wrong_field": dict(invoices_wrong),
            "invoices_with_wrong_line_amount": line_wrong,
            "fields": {f: {"right": right[f], "blank": blank[f], "wrong": wrong[f]} for f in FIELDS},
            "false_rule_failures": dict(extra_rules),
            "s_per_photo": round(sum(r["s"] for r in rows[1:]) / max(n - 1, 1), 1)}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dir", type=Path, default=Path("data/synth_invoices"))
    p.add_argument("--raw", type=Path, default=Path("eval/results/vlm_photos_raw.jsonl"))
    p.add_argument("--read", action="store_true", help="đọc ảnh bằng VLM (GPU) trước khi chấm")
    args = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    labels = [json.loads(l) for l in (args.dir / "labels.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    args.raw.parent.mkdir(parents=True, exist_ok=True)
    if args.read:
        read_all(labels, args.dir, args.raw)
    print(json.dumps(score(labels, args.raw), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
