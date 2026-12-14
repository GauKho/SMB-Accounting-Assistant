"""Generate fake Vietnamese VAT e-invoices (XML + text-layer PDF) with ground-truth labels.

    python -m scripts.gen_invoices --n 200 --out data/synth_invoices --seed 0

Every invoice is synthetic: company names, tax ids (prefix 99, not a real province code),
addresses and bank accounts are invented, and each PDF carries a "dữ liệu giả" footer.
Output:
    xml/INV-0001.xml, pdf/INV-0001.pdf   same invoice in both formats (a duplicate pair by design)
    labels.jsonl                         truth Invoice (core.schemas field names), category, fault,
                                         expected_failed (codes from core.accounting_rules.validate)

PDF layout follows a common e-invoice print: seller block, title, symbol/number/date, buyer
block, item table, totals box, amount in words, signatures.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from config import Settings
from core.accounting_rules import validate
from core.schemas import Invoice, InvoiceLine

FONT_DIR = Path("C:/Windows/Fonts")
FOOTER = "Hóa đơn mẫu tổng hợp tự động: dữ liệu giả, không có giá trị pháp lý."

# category -> (seller name stems, items: (name, unit, price range in đồng, vat rates))
CATALOG: dict[str, tuple[list[str], list[tuple[str, str, tuple[int, int], tuple]]]] = {
    "hang_hoa_mua_vao": (["Thương mại Minh Phát", "Phân phối Hòa Bình", "Bán buôn Tân Tiến"], [
        ("Nước giải khát đóng chai 500ml", "Thùng", (90_000, 160_000), (0.1, 0.08)),
        ("Mì ăn liền", "Thùng", (95_000, 130_000), (0.1, 0.08)),
        ("Dầu ăn 1 lít", "Chai", (40_000, 65_000), (0.1, 0.08)),
        ("Đường kính trắng", "Kg", (18_000, 28_000), (0.1, 0.05)),
        ("Bột giặt 3kg", "Túi", (120_000, 190_000), (0.1, 0.08)),
    ]),
    "nguyen_vat_lieu": (["Vật liệu Xây dựng Phú Cường", "Thép Đông Á Mới", "Nhựa Kỹ thuật An Khang"], [
        ("Xi măng PCB40", "Bao", (80_000, 110_000), (0.1, 0.08)),
        ("Thép cuộn phi 6", "Kg", (15_000, 21_000), (0.1, 0.08)),
        ("Hạt nhựa PP", "Kg", (28_000, 42_000), (0.1, 0.08)),
        ("Vải cotton khổ 1,6m", "Mét", (45_000, 90_000), (0.1, 0.08)),
    ]),
    "dien_nuoc": (["Điện lực Khu vực Mẫu", "Cấp nước Sông Xanh"], [
        ("Tiền điện kỳ tháng", "kWh", (2_000, 3_200), (0.1, 0.08)),
        ("Tiền nước sinh hoạt", "m3", (9_000, 18_000), (0.05,)),
    ]),
    "thue_mat_bang": (["Quản lý Bất động sản Thiên Long", "Đầu tư Mặt bằng Phố Mới"], [
        ("Tiền thuê mặt bằng tháng", "Tháng", (5_000_000, 25_000_000), (0.1,)),
        ("Phí quản lý tòa nhà", "Tháng", (500_000, 2_000_000), (0.1, 0.08)),
    ]),
    "van_chuyen": (["Vận tải Nhanh Bắc Nam", "Giao nhận Hòa Phong"], [
        ("Cước vận chuyển hàng hóa", "Chuyến", (300_000, 4_000_000), (0.1, 0.08)),
        ("Phí bốc xếp", "Lần", (100_000, 500_000), (0.1, 0.08)),
    ]),
    "van_phong_pham": (["Văn phòng phẩm Hồng Hà Mẫu", "Thiết bị Văn phòng Sao Mai"], [
        ("Giấy in A4 70gsm", "Ram", (60_000, 95_000), (0.1, 0.08)),
        ("Bút bi xanh", "Hộp", (35_000, 60_000), (0.1, 0.08)),
        ("Mực in laser", "Hộp", (350_000, 900_000), (0.1, 0.08)),
        ("Sách hướng dẫn kế toán", "Cuốn", (80_000, 150_000), ("KCT",)),
    ]),
    "sua_chua_bao_tri": (["Kỹ thuật Điện lạnh Bách Khoa", "Dịch vụ Sửa chữa Toàn Tâm"], [
        ("Bảo dưỡng máy điều hòa", "Lần", (250_000, 600_000), (0.1, 0.08)),
        ("Sửa chữa máy in", "Lần", (300_000, 1_500_000), (0.1, 0.08)),
        ("Thay linh kiện máy bơm", "Bộ", (400_000, 2_500_000), (0.1, 0.08)),
    ]),
    "dich_vu_khac": (["Giải pháp Phần mềm Việt Tín", "Tư vấn Doanh nghiệp Kim Ngân"], [
        ("Phí dịch vụ phần mềm kế toán", "Tháng", (300_000, 2_000_000), (0.1, 0.08)),
        ("Dịch vụ tư vấn thuế", "Gói", (1_000_000, 8_000_000), (0.1, 0.08)),
        ("Phí đào tạo nhân viên", "Khóa", (1_500_000, 6_000_000), (0.0, 0.1)),
    ]),
}
BUYERS = ["Công ty TNHH Bán lẻ An Bình Mẫu", "Hộ kinh doanh Cửa hàng Thu Hà Mẫu", "Công ty TNHH Dịch vụ Ăn uống Bếp Việt Mẫu"]
STREETS = ["Nguyễn Trãi", "Lê Lợi", "Trần Hưng Đạo", "Hai Bà Trưng", "Phan Đình Phùng", "Lý Thường Kiệt"]
CITIES = ["Hà Nội", "TP. Hồ Chí Minh", "Đà Nẵng", "Hải Phòng", "Cần Thơ"]
FAULTS = {  # name -> weight; "ok" covers valid variants (KCT, several VAT rates)
    "ok": 60, "total_mismatch": 6, "vat_mismatch": 6, "line_amount": 6, "missing_seller_tax_id": 5,
    "bad_tax_id": 5, "bad_vat_rate": 4, "old_date": 4, "future_date": 4,
    "missing_buyer_tax_id": 5, "wrong_buyer_tax_id": 5,
}
SHOP_TAX_ID = "9900000001"  # fake shop that buys every invoice; labels are computed with SHOP_TAX_ID set


# --------------------------------------------------------------------------- amounts in words

_DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


def _three(n: int, full: bool) -> list[str]:
    """Read 0..999; full=True pads 'không trăm'/'linh' as inside a larger number."""
    h, t, u = n // 100, n // 10 % 10, n % 10
    words: list[str] = []
    if h or full:
        words += [_DIGITS[h], "trăm"]
    if t == 0:
        if u and (h or full):
            words.append("linh")
    elif t == 1:
        words.append("mười")
    else:
        words += [_DIGITS[t], "mươi"]
    if u:
        if u == 1 and t >= 2:
            words.append("mốt")
        elif u == 5 and t >= 1:
            words.append("lăm")
        else:
            words.append(_DIGITS[u])
    return words


def doc_so(n: int) -> str:
    """Vietnamese reading of an amount in đồng: 6844 -> 'Sáu nghìn tám trăm bốn mươi bốn đồng'."""
    if n < 0:
        raise ValueError(f"amount must be >= 0: {n}")
    if n == 0:
        return "Không đồng"
    units = ["", "nghìn", "triệu", "tỷ", "nghìn tỷ", "triệu tỷ"]
    groups = []
    while n:
        groups.append(n % 1000)
        n //= 1000
    words: list[str] = []
    for i in range(len(groups) - 1, -1, -1):
        if groups[i]:
            words += _three(groups[i], full=bool(words))
            words += units[i].split()
    text = " ".join(words) + " đồng"
    return text[0].upper() + text[1:]


def vnd(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def qty_text(q: float) -> str:
    return str(int(q)) if q == int(q) else f"{q:g}".replace(".", ",")


# --------------------------------------------------------------------------- invoice data

def fake_tax_id(rng: random.Random) -> str:
    return "99" + "".join(rng.choice("0123456789") for _ in range(8))


def address(rng: random.Random) -> str:
    return f"Số {rng.randint(1, 300)} {rng.choice(STREETS)}, {rng.choice(CITIES)}"


def make_invoice(i: int, rng: random.Random, today: date, fault: str) -> dict:
    category = rng.choice(list(CATALOG))
    stems, items = CATALOG[category]
    picks = rng.sample(items, k=rng.randint(1, min(4, len(items))))
    lines = []
    for name, unit, (lo, hi), rates in picks:
        qty = float(rng.choice([1, 1, 2, 3, 5, 10, 12, 20])) if unit not in ("kWh", "m3", "Kg", "Mét") else float(rng.randint(10, 600))
        price = rng.randrange(lo, hi + 1, 1000) if hi - lo > 1000 else rng.randint(lo, hi)
        rate = rng.choice(rates)
        label = rate if isinstance(rate, str) else None
        lines.append({"description": name, "unit": unit, "quantity": qty, "unit_price": price,
                      "amount": round(qty * price), "vat_rate": None if label else rate, "vat_label": label})
    inv_date = today - timedelta(days=rng.randint(0, 300))
    seller_tax_id = fake_tax_id(rng)
    year = inv_date.year % 100
    data = {
        "id": f"INV-{i:04d}",
        "category": category,
        "fault": fault,
        "form": "1",
        "series": f"C{year:02d}T{rng.choice('ABCDEFGH')}{rng.choice('ABCDEFGH')}",
        "invoice_number": f"{rng.randint(1, 99_999_999):08d}",
        "invoice_date": inv_date.isoformat(),
        "seller_name": f"Công ty TNHH {rng.choice(stems)}",
        "seller_tax_id": seller_tax_id,
        "seller_address": address(rng),
        "seller_bank": f"{rng.randint(10**11, 10**12 - 1)} tại Ngân hàng Mẫu Thử Nghiệm",
        "buyer_name": rng.choice(BUYERS),
        "buyer_tax_id": SHOP_TAX_ID,
        "buyer_address": address(rng),
        "lines": lines,
    }
    apply_fault(data, rng, today)
    return data


def recompute(data: dict) -> None:
    data["subtotal"] = sum(l["amount"] for l in data["lines"])
    groups: dict[float, int] = {}
    for l in data["lines"]:
        if l["vat_rate"] is not None:
            groups[l["vat_rate"]] = groups.get(l["vat_rate"], 0) + l["amount"]
    data["vat_amount"] = sum(round(amount * rate) for rate, amount in groups.items())  # rounded per rate group
    data["total_amount"] = data["subtotal"] + data["vat_amount"]


def _delta(rng: random.Random, base: int) -> int:
    """A visible error (>= 1.000 đ) below half of base, so amounts stay positive."""
    return max(1_000, rng.randint(1, max(1, base // 2000)) * 1000)


def apply_fault(data: dict, rng: random.Random, today: date) -> None:
    """Change what is printed so exactly the intended rule fails; totals stay as printed."""
    f = data["fault"]
    if f == "line_amount":
        line = rng.choice(data["lines"])
        line["amount"] += rng.choice([-1, 1]) * _delta(rng, line["amount"])
    if f == "bad_vat_rate":
        for line in data["lines"]:
            line["vat_rate"], line["vat_label"] = 0.12, None
    if f == "old_date":
        data["invoice_date"] = (today - timedelta(days=rng.randint(400, 800))).isoformat()
    if f == "future_date":
        data["invoice_date"] = (today + timedelta(days=rng.randint(3, 40))).isoformat()
    if f == "bad_tax_id":
        data["seller_tax_id"] = data["seller_tax_id"][:9]
    if f == "missing_seller_tax_id":
        data["seller_tax_id"] = None
    if f == "missing_buyer_tax_id":
        data["buyer_tax_id"] = None
    if f == "wrong_buyer_tax_id":
        while data["buyer_tax_id"] == SHOP_TAX_ID:
            data["buyer_tax_id"] = fake_tax_id(rng)
    recompute(data)
    if f == "total_mismatch":
        data["total_amount"] += rng.choice([-1, 1]) * _delta(rng, data["total_amount"])
    if f == "vat_mismatch":
        delta = rng.choice([-1, 1]) * _delta(rng, data["vat_amount"] or data["subtotal"])
        data["vat_amount"] += delta
        data["total_amount"] += delta  # total consistent with the printed VAT


def truth_invoice(data: dict) -> Invoice:
    lines = [InvoiceLine(description=l["description"], quantity=l["quantity"], unit_price=l["unit_price"],
                         amount=l["amount"], vat_rate=l["vat_rate"], vat_label=l["vat_label"], confidence=1.0)
             for l in data["lines"]]
    return Invoice(
        seller_name=data["seller_name"], seller_tax_id=data["seller_tax_id"],
        buyer_name=data["buyer_name"], buyer_tax_id=data["buyer_tax_id"],
        invoice_symbol=data["form"] + data["series"], invoice_number=data["invoice_number"],
        invoice_date=data["invoice_date"], subtotal=data["subtotal"], vat_amount=data["vat_amount"],
        total_amount=data["total_amount"], lines=lines,
        field_conf={k: 1.0 for k in ("seller_name", "seller_tax_id", "invoice_symbol", "invoice_number",
                                     "invoice_date", "subtotal", "vat_amount", "total_amount")},
    )


def rate_text(line: dict) -> str:
    return line["vat_label"] or f"{line['vat_rate'] * 100:g}%"


# --------------------------------------------------------------------------- XML

def build_xml(data: dict) -> str:
    """Tag layout as understood from QĐ 1450/QĐ-TCT; verify against a real invoice XML before relying on it."""
    e = lambda v: escape(str(v))  # noqa: E731
    seller_mst = f"<MST>{e(data['seller_tax_id'])}</MST>" if data["seller_tax_id"] else ""
    buyer_mst = f"<MST>{e(data['buyer_tax_id'])}</MST>" if data["buyer_tax_id"] else ""
    items = "".join(
        f"<HHDVu><TChat>1</TChat><STT>{n}</STT><THHDVu>{e(l['description'])}</THHDVu><DVTinh>{e(l['unit'])}</DVTinh>"
        f"<SLuong>{l['quantity']:g}</SLuong><DGia>{l['unit_price']}</DGia><ThTien>{l['amount']}</ThTien>"
        f"<TSuat>{rate_text(l)}</TSuat></HHDVu>"
        for n, l in enumerate(data["lines"], 1))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<HDon><DLHDon Id="data">'
        f"<TTChung><PBan>2.0.1</PBan><THDon>Hóa đơn giá trị gia tăng</THDon><KHMSHDon>{data['form']}</KHMSHDon>"
        f"<KHHDon>{data['series']}</KHHDon><SHDon>{data['invoice_number']}</SHDon><NLap>{data['invoice_date']}</NLap>"
        "<DVTTe>VND</DVTTe><TGia>1</TGia><HTTToan>TM/CK</HTTToan></TTChung>"
        f"<NDHDon><NBan><Ten>{e(data['seller_name'])}</Ten>{seller_mst}<DChi>{e(data['seller_address'])}</DChi></NBan>"
        f"<NMua><Ten>{e(data['buyer_name'])}</Ten>{buyer_mst}<DChi>{e(data['buyer_address'])}</DChi></NMua>"
        f"<DSHHDVu>{items}</DSHHDVu>"
        f"<TToan><TgTCThue>{data['subtotal']}</TgTCThue><TgTThue>{data['vat_amount']}</TgTThue>"
        f"<TgTTTBSo>{data['total_amount']}</TgTTTBSo><TgTTTBChu>{e(doc_so(data['total_amount']))}</TgTTTBChu></TToan>"
        "</NDHDon></DLHDon></HDon>\n"
    )


# --------------------------------------------------------------------------- PDF

def register_fonts(font_dir: Path) -> None:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for name, file in (("Inv", "arial.ttf"), ("Inv-Bold", "arialbd.ttf"), ("Inv-Italic", "ariali.ttf")):
        pdfmetrics.registerFont(TTFont(name, str(font_dir / file)))


PDF_STYLES = ("header_signed", "header_only", "labelled")  # where the seller name appears


def build_pdf(data: dict, path: Path, bilingual: bool, style: str = "header_signed") -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    W, H = A4
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setTitle(data["id"])
    L, R = 40, W - 40

    def text(x, y, s, size=9, font="Inv", align="left"):
        c.setFont(font, size)
        {"left": c.drawString, "right": c.drawRightString, "center": c.drawCentredString}[align](x, y, s)

    lab = (lambda vi, en: f"{vi} ({en})") if bilingual else (lambda vi, en: vi)
    c.rect(L - 10, 40, R - L + 20, H - 80)
    # seller block
    y = H - 70
    if style == "labelled":
        text(L, y, f"{lab('Đơn vị bán hàng', 'Seller')}: {data['seller_name']}", 11, "Inv-Bold")
    else:
        text(L, y, data["seller_name"].upper(), 11, "Inv-Bold")
    y -= 14
    text(L, y, f"{lab('Mã số thuế', 'Tax code')}: {data['seller_tax_id'] or ''}")
    y -= 12
    text(L, y, f"{lab('Địa chỉ', 'Address')}: {data['seller_address']}")
    y -= 12
    text(L, y, f"{lab('Số tài khoản', 'Account No.')}: {data['seller_bank']}")
    # title + symbol/number/date
    y -= 30
    text(W / 2, y, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG", 15, "Inv-Bold", "center")
    if bilingual:
        y -= 14
        text(W / 2, y, "(VAT INVOICE)", 10, "Inv-Italic", "center")
    d = date.fromisoformat(data["invoice_date"])
    y -= 16
    text(W / 2, y, f"Ngày {d.day:02d} tháng {d.month:02d} năm {d.year}", 9, "Inv-Italic", "center")
    text(R, y + 16, f"{lab('Ký hiệu', 'Serial')}: {data['form']}{data['series']}", 9, "Inv", "right")
    text(R, y, f"{lab('Số', 'No.')}: {data['invoice_number']}", 9, "Inv-Bold", "right")
    # buyer block
    y -= 26
    c.line(L - 10, y + 12, R + 10, y + 12)
    for label, value in ((lab("Tên đơn vị", "Company"), data["buyer_name"]),
                         (lab("Mã số thuế", "Tax code"), data["buyer_tax_id"]),
                         (lab("Địa chỉ", "Address"), data["buyer_address"]),
                         (lab("Hình thức thanh toán", "Payment method"), "TM/CK")):
        if value is None:  # missing_buyer_tax_id: the line is not printed at all
            continue
        text(L, y, f"{label}: {value}")
        y -= 12
    # item table
    cols = [L, L + 25, L + 245, L + 290, L + 340, L + 410, L + 455, R]
    heads = ["STT", "Tên hàng hóa, dịch vụ", "ĐVT", "Số lượng", "Đơn giá", "Thuế suất", "Thành tiền"]
    y -= 8
    top = y + 10
    c.line(L - 10, top, R + 10, top)
    for x, h in zip(cols, heads):
        text(x + 2, y - 4, h, 8, "Inv-Bold")
    y -= 16
    c.line(L - 10, y + 6, R + 10, y + 6)
    for n, l in enumerate(data["lines"], 1):
        y -= 8
        cells = [str(n), l["description"], l["unit"], qty_text(l["quantity"]), vnd(l["unit_price"]), rate_text(l), vnd(l["amount"])]
        for k, (x, s) in enumerate(zip(cols, cells)):
            if k >= 3:
                text(cols[k + 1] - 4, y, s, 8, "Inv", "right")
            else:
                text(x + 2, y, s, 8)
        y -= 8
    c.line(L - 10, y, R + 10, y)
    # totals box
    y -= 16
    rates = sorted({rate_text(l) for l in data["lines"]})
    for label, value in ((lab("Cộng tiền hàng", "Sub total"), data["subtotal"]),
                         (lab(f"Thuế suất GTGT {', '.join(rates)} - Tiền thuế GTGT", "VAT amount"), data["vat_amount"]),
                         (lab("Tổng cộng tiền thanh toán", "Total payment"), data["total_amount"])):
        bold = "Tổng cộng" in label
        text(R - 110, y, f"{label}:", 9, "Inv-Bold" if bold else "Inv", "right")
        text(R, y, vnd(value), 9, "Inv-Bold" if bold else "Inv", "right")
        y -= 13
    text(L, y - 4, f"{lab('Số tiền viết bằng chữ', 'In words')}: {doc_so(data['total_amount'])}.", 9, "Inv-Italic")
    # signatures
    y -= 50
    text(L + 80, y, "Người mua hàng", 9, "Inv-Bold", "center")
    text(R - 80, y, "Người bán hàng", 9, "Inv-Bold", "center")
    text(R - 80, y - 12, "(Ký điện tử)", 8, "Inv-Italic", "center")
    if style != "header_only":
        text(R - 80, y - 26, f"Ký bởi: {data['seller_name']}", 7, "Inv", "center")
    text(W / 2, 50, FOOTER, 7, "Inv-Italic", "center")
    c.showPage()
    c.save()


# --------------------------------------------------------------------------- main

def generate(n: int, out: Path, seed: int, today: date, bilingual_share: float, font_dir: Path) -> list[dict]:
    rng = random.Random(seed)
    settings = Settings(_env_file=None, shop_tax_id=SHOP_TAX_ID)
    register_fonts(font_dir)
    (out / "xml").mkdir(parents=True, exist_ok=True)
    (out / "pdf").mkdir(parents=True, exist_ok=True)
    labels = []
    names, weights = zip(*FAULTS.items())
    for i in range(1, n + 1):
        fault = rng.choices(names, weights)[0]
        data = make_invoice(i, rng, today, fault)
        truth = truth_invoice(data)
        failed = sorted(c.code for c in validate(truth, today=today, settings=settings) if c.failed)
        if fault == "ok" and failed:
            raise AssertionError(f"{data['id']}: clean invoice fails {failed}")
        bilingual = rng.random() < bilingual_share
        style = rng.choice(PDF_STYLES)
        (out / "xml" / f"{data['id']}.xml").write_text(build_xml(data), encoding="utf-8")
        build_pdf(data, out / "pdf" / f"{data['id']}.pdf", bilingual, style)
        labels.append({"id": data["id"], "category": data["category"], "fault": fault, "expected_failed": failed,
                       "bilingual_pdf": bilingual, "pdf_style": style, "generated_on": today.isoformat(),
                       "invoice": truth.model_dump()})
    with open(out / "labels.jsonl", "w", encoding="utf-8") as fh:
        for row in labels:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return labels


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--n", type=int, default=200)
    p.add_argument("--out", type=Path, default=Path("data/synth_invoices"))
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--today", type=date.fromisoformat, default=date.today(), help="reference date (YYYY-MM-DD)")
    p.add_argument("--bilingual", type=float, default=0.3, help="share of PDFs with 'Ký hiệu (Serial)' labels")
    p.add_argument("--font-dir", type=Path, default=FONT_DIR, help="folder with arial.ttf, arialbd.ttf, ariali.ttf")
    a = p.parse_args(argv)
    labels = generate(a.n, a.out, a.seed, a.today, a.bilingual, a.font_dir)
    counts: dict[str, int] = {}
    for row in labels:
        counts[row["fault"]] = counts.get(row["fault"], 0) + 1
    sys.stdout.reconfigure(encoding="utf-8")
    print(f"{len(labels)} hóa đơn -> {a.out} | lỗi cài: {counts}")


if __name__ == "__main__":
    main()
