"""Pure-Python readers for electronic invoices (XML and text-layer PDF).

No MCP / LangGraph / LangChain imports (`core/` stays pure). Money is int VND;
tax rate is a fraction (0.1 = 10%).

XML element names follow the project plan / spec A.11 table:

    DLHDon/TTChung/KHHDon   invoice symbol (ky hieu)
    DLHDon/TTChung/SHDon    invoice number (so)
    DLHDon/TTChung/NLap     invoice date (ISO YYYY-MM-DD)
    NBan/Ten, NBan/MST      seller name / tax id
    NMua/Ten, NMua/MST      buyer name / tax id
    DSHHDVu/HHDVu/THHDVu    line items (STT, TenHH, SLuong, DGia, ThTien, TSuat)
    TToan/TgTCThue          subtotal (tien thue suat, pre-tax)
    TToan/TgTThue           VAT amount (thue GTGT)
    TToan/TgTTTBSo          total amount (tong thanh toan)

Notes:
- Real QD 1450/QD-TCT XML may use different element names; names here follow the
  plan/A.11 table exactly (spec 5.2 allows adjusting the docstring only).
- TSuat: "10%" -> 0.1; "KCT"/"KKKNT" -> vat_label (vat_rate unchanged). Any
  other/unparseable value -> treated as missing (vat_rate = None).
- Every field that is read -> field_conf 1.0; missing -> 0.0. source = "xml".
- Parse errors and XML attacks (XXE / entity bombs) -> DomainError("UNREADABLE").
  defusedxml is used, so external entities / DTDs are never resolved.
"""

from __future__ import annotations

import io
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

import defusedxml.ElementTree as ET
import pdfplumber

from core.errors import DomainError
from core.schemas import HEADER_FIELDS, Invoice, InvoiceLine

# --------------------------------------------------------------------------- #
# sniff
# --------------------------------------------------------------------------- #


def sniff(data: bytes) -> Literal["xml", "pdf", "image", "other"]:
    """Identify document type by magic bytes.

    PDF: starts with b"%PDF-".  XML: strip BOM/whitespace, starts with b"<".
    Everything else: "other".
    """
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):  # JPEG, PNG
        return "image"
    stripped = data.lstrip()
    if stripped.startswith(b"\xef\xbb\xbf"):
        stripped = stripped[3:]
    stripped = stripped.lstrip()
    if stripped.startswith(b"<"):
        return "xml"
    return "other"


# --------------------------------------------------------------------------- #
# parse_vnd
# --------------------------------------------------------------------------- #


def parse_vnd(text: str | None) -> int | None:
    """Parse a Vietnamese money string into integer dong.

    "1.250.000"       -> 1250000   (dot = thousands separator)
    "1.250.000,50"    -> 1250001   (comma = decimal, round half up)
    "1250000.00"      -> 1250000   (dot = decimal point with 2 decimals)
    "1250000"         -> 1250000
    None              -> None
    """
    if text is None:
        return None
    s = text.strip()
    if s == "":
        return None

    if "," in s:
        # Vietnamese convention: dot separates thousands, comma is decimal.
        normalized = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d+\.\d{2}", s):
        # Plain decimal with 2 fractional digits, e.g. "1250000.00".
        normalized = s
    else:
        # Thousands dots only.
        normalized = s.replace(".", "")

    return int(Decimal(normalized).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _present(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip() != ""
    return True


def _find_text(elem, path: str) -> str | None:
    """Text of the first matching child element, stripped, or None."""
    if elem is None:
        return None
    found = elem.find(path)
    if found is None:
        return None
    text = (found.text or "").strip()
    return text or None


def _dlh_don(root):
    """Return the DLHDon element (root itself or direct child)."""
    if root.tag == "DLHDon":
        return root
    return root.find("DLHDon")


def _content(dlh):
    """Element holding NBan/NMua/DSHHDVu/TToan: DLHDon/NDHDon (QD 1450) or DLHDon itself."""
    if dlh is None:
        return None
    nd = dlh.find("NDHDon")
    return nd if nd is not None else dlh


def _parse_qty(text: str | None, *, decimal: str) -> float | None:
    """Quantity: XML uses '.' as decimal point; printed Vietnamese uses ',' (dots group thousands)."""
    if text is None or not text.strip():
        return None
    t = text.strip()
    t = t.replace(",", ".") if decimal == "." else t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def _parse_tsuat(value: str | None):
    """Parse TSuat into (vat_rate, vat_label).

    "10%" -> (0.1, None); "KCT"/"KKKNT" -> (None, "KCT"/"KKKNT");
    anything else/unparseable -> (None, None).
    """
    if value is None:
        return None, None
    v = value.strip()
    if not v:
        return None, None
    upper = v.upper()
    if upper in ("KCT", "KKKNT"):
        return None, upper
    if upper.endswith("%"):
        try:
            rate = float(v[:-1].strip()) / 100.0
            return rate, None
        except ValueError:
            return None, None
    return None, None


# --------------------------------------------------------------------------- #
# parse_einvoice_xml
# --------------------------------------------------------------------------- #


def parse_einvoice_xml(data: bytes) -> Invoice:
    """Parse an e-invoice XML document into an Invoice.

    Raises DomainError("UNREADABLE", ...) on any parse error or XML attack
    (DOCTYPE / external entities). defusedxml prevents entity resolution.
    """
    try:
        root = ET.fromstring(data)
    except Exception as exc:  # includes DTDForbidden / EntitiesForbidden / parse errors
        raise DomainError("UNREADABLE", f"khong the doc XML hoa don: {exc}") from exc

    dlh = _dlh_don(root)
    tt = dlh.find("TTChung") if dlh is not None else None

    invoice_symbol = _find_text(tt, "KHHDon") if tt is not None else None
    form = _find_text(tt, "KHMSHDon") if tt is not None else None  # mau so "1"; printed symbol is "1C26TAA"
    if invoice_symbol and form and not invoice_symbol.startswith(form):
        invoice_symbol = form + invoice_symbol
    invoice_number = _find_text(tt, "SHDon") if tt is not None else None
    invoice_date = _find_text(tt, "NLap") if tt is not None else None

    body = _content(dlh)
    nban = body.find("NBan") if body is not None else None
    nmua = body.find("NMua") if body is not None else None

    seller_name = _find_text(nban, "Ten") if nban is not None else None
    seller_tax_id = _find_text(nban, "MST") if nban is not None else None
    buyer_name = _find_text(nmua, "Ten") if nmua is not None else None
    buyer_tax_id = _find_text(nmua, "MST") if nmua is not None else None

    ttoan = body.find("TToan") if body is not None else None
    subtotal = parse_vnd(_find_text(ttoan, "TgTCThue")) if ttoan is not None else None
    vat_amount = parse_vnd(_find_text(ttoan, "TgTThue")) if ttoan is not None else None
    total_amount = parse_vnd(_find_text(ttoan, "TgTTTBSo")) if ttoan is not None else None

    lines: list[InvoiceLine] = []
    dsh = body.find("DSHHDVu") if body is not None else None
    if dsh is not None:
        for hhdvu in dsh.findall("HHDVu"):
            th = hhdvu.find("THHDVu")
            if th is None:
                continue
            if len(th):  # nested: THHDVu holds TenHH, SLuong...
                item, ten_hh = th, _find_text(th, "TenHH") or ""
            else:  # QD 1450: THHDVu is the item name, fields are its siblings
                item, ten_hh = hhdvu, (th.text or "").strip()
            sluong = _parse_qty(_find_text(item, "SLuong"), decimal=".")
            d_gia = parse_vnd(_find_text(item, "DGia"))
            th_tien = parse_vnd(_find_text(item, "ThTien"))
            vat_rate, vat_label = _parse_tsuat(_find_text(item, "TSuat"))
            lines.append(
                InvoiceLine(
                    description=ten_hh,
                    quantity=sluong,
                    unit_price=d_gia,
                    amount=th_tien,
                    vat_rate=vat_rate,
                    vat_label=vat_label,
                    confidence=1.0,
                )
            )

    fields_map = {
        "seller_name": seller_name,
        "seller_tax_id": seller_tax_id,
        "invoice_symbol": invoice_symbol,
        "invoice_number": invoice_number,
        "invoice_date": invoice_date,
        "subtotal": subtotal,
        "vat_amount": vat_amount,
        "total_amount": total_amount,
    }
    field_conf = {name: (1.0 if _present(fields_map[name]) else 0.0) for name in HEADER_FIELDS}

    return Invoice(
        seller_name=seller_name,
        seller_tax_id=seller_tax_id,
        buyer_name=buyer_name,
        buyer_tax_id=buyer_tax_id,
        invoice_number=invoice_number,
        invoice_symbol=invoice_symbol,
        invoice_date=invoice_date,
        subtotal=subtotal,
        vat_amount=vat_amount,
        total_amount=total_amount,
        lines=lines,
        field_conf=field_conf,
        source="xml",
    )


# --------------------------------------------------------------------------- #
# parse_pdf_text
# --------------------------------------------------------------------------- #


def _strip_accents(text: str) -> str:
    """Remove diacritics (accent-insensitive matching helper); 'đ' -> 'd'.

    For NFC Vietnamese text the result has the same length, so match offsets map back.
    """
    normalized = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")


_RATE_TOKEN = re.compile(r"^(\d+(?:[.,]\d+)?%|KCT|KKKNT)$", re.IGNORECASE)
_TABLE_STOP = ("tien", "thue", "tong", "cong", "mst", "ma so thue", "ky hieu", "so:", "ngay:", "so tien")


def _extract_table_lines(full_text: str) -> list[dict]:
    """Extract line-item rows from PDF text.

    Header row: accent-insensitive "ten hang", "so luong", "don gia", "thanh tien".
    Optional columns, detected from the header: STT (leading row number), DVT (one
    token before the quantity), thue suat (a "10%"/"KCT" token before the amount).
    Row: [STT] description [DVT] quantity unit_price [rate] amount.
    """
    lines = full_text.splitlines()
    header = None
    for idx, line in enumerate(lines):
        norm_line = _strip_accents(line).lower()
        if all(k in norm_line for k in ("ten hang", "so luong", "don gia", "thanh tien")):
            header = (idx, norm_line)
            break
    if header is None:
        return []
    start, head = header
    has_stt = head.lstrip().startswith("stt")
    has_unit = "dvt" in head.split()

    items: list[dict] = []
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if not stripped:
            break
        if _strip_accents(stripped).lower().startswith(_TABLE_STOP):
            break
        tokens = stripped.split()
        if has_stt and tokens and tokens[0].isdigit():
            tokens = tokens[1:]
        vat_rate, vat_label = None, None
        if len(tokens) >= 2 and _RATE_TOKEN.match(tokens[-2]):
            vat_rate, vat_label = _parse_tsuat(tokens[-2].replace(",", "."))
            tokens = tokens[:-2] + tokens[-1:]
        if len(tokens) < 4 + has_unit:
            continue
        try:
            amount = parse_vnd(tokens[-1])
            unit_price = parse_vnd(tokens[-2])
        except Exception:
            continue
        quantity = _parse_qty(tokens[-3], decimal=",")
        if amount is None or unit_price is None or quantity is None:
            continue
        description = " ".join(tokens[: -4 if has_unit else -3])
        items.append(
            {
                "description": description,
                "quantity": quantity,
                "unit_price": unit_price,
                "amount": amount,
                "vat_rate": vat_rate,
                "vat_label": vat_label,
            }
        )
    return items


def parse_pdf_text(data: bytes, *, max_pages: int) -> Invoice | None:
    """Parse a text-layer PDF invoice into an Invoice, or None if no text.

    Reads at most `max_pages` pages. Header fields (symbol, number, date, tax
    id, totals) are extracted with regexes matched accent-insensitively.
    Read fields get field_conf 0.95; if no line items are found every
    field_conf is 0.0 (gate chuan duyet). source = "pdf_text".
    """
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            pages = pdf.pages[:max_pages]
            parts: list[str] = []
            for page in pages:
                try:
                    parts.append(page.extract_text() or "")
                except Exception:
                    parts.append("")
    except Exception:
        return None

    full_text = unicodedata.normalize("NFC", "\n".join(parts))
    if not full_text.strip():
        return None

    norm = _strip_accents(full_text).lower()
    label = r"(?:\s*\([^)\n]*\))?[ \t]*:[ \t]*"  # optional "(English)", colon; value stays on the same line

    def _search(pattern: str) -> str | None:
        m = re.search(pattern, norm)
        return m.group(1) if m else None

    def _value_at(pattern: str, pos: int = 0) -> str | None:
        """Original-case text after the first match of pattern at or after pos (searched in norm), to end of line."""
        m = re.compile(pattern + label + r"([^\n]*)").search(norm, pos)
        if not m:
            return None
        start = m.start(1)  # _strip_accents keeps Vietnamese text the same length (NFC in, base letters out)
        value = full_text[start : full_text.find("\n", start) if "\n" in full_text[start:] else None].strip()
        return value or None

    seller_name = _value_at(r"(?:^|\n)(?:ten don vi ban hang|don vi ban hang|nguoi ban hang|nguoi ban)") \
        or _value_at(r"ky boi")  # e-signature line names the seller
    if seller_name is None:  # template without label: company name heads the page, above the title
        for line in full_text.splitlines():
            n = _strip_accents(line).lower()
            if "hoa don" in n:
                break
            if re.match(r"(cong ty|ho kinh doanh|chi nhanh|doanh nghiep)", n.strip()):
                seller_name = line.strip()
                break
    invoice_symbol = _search(r"ky hieu" + label + r"(\S+)")
    invoice_symbol = invoice_symbol.upper() if invoice_symbol else None  # searched lowercased text; symbols are uppercase
    invoice_number = _search(r"(?:^|\s)so" + label + r"(\d+)")
    iso = _search(r"ngay" + label + r"(\d{4}-\d{2}-\d{2})")
    written = re.search(r"ngay\s+(\d{1,2})\s+thang\s+(\d{1,2})\s+nam\s+(\d{4})", norm)
    invoice_date = iso or (f"{written.group(3)}-{int(written.group(2)):02d}-{int(written.group(1)):02d}" if written else None)
    # Digits may be printed in groups ("0312 345 678", boxes); spaces are dropped, the branch dash is kept.
    tax_id_re = re.compile(r"(?:ma so thue|mst)" + label + r"(\d(?:[\d \t-]*\d)?)?")

    def _tax_id(m) -> str | None:
        return re.sub(r"[ \t]", "", m.group(1)) if m and m.group(1) else None

    seller_tax_m = tax_id_re.search(norm)  # first one is the seller's
    seller_tax_id = _tax_id(seller_tax_m)
    # Buyer block starts at a labelled buyer heading after the seller's tax id; the signature box
    # "Nguoi mua hang" has no colon, so it never opens the block.
    buyer_name = buyer_tax_id = None
    buyer_label = r"(?:ho ten nguoi mua hang|nguoi mua hang|nguoi mua|don vi mua hang|don vi mua|ten don vi)"
    buyer_head = re.compile(buyer_label + label).search(norm, seller_tax_m.end() if seller_tax_m else 0)
    if buyer_head:
        buyer_name = _value_at(buyer_label, buyer_head.start())
        # Buyer block ends at the item table header, at most 8 lines on: a footer MST is not the buyer's.
        table = re.compile(r"\n[ \t]*(?:stt\b|ten hang)").search(norm, buyer_head.end())
        eight_lines = re.compile(r"(?:[^\n]*\n){8}").match(norm, buyer_head.end())
        block_end = min(table.start() if table else len(norm), eight_lines.end() if eight_lines else len(norm))
        buyer_tax_id = _tax_id(tax_id_re.search(norm, buyer_head.end(), block_end))
    subtotal_raw = _search(r"(?:cong tien hang|tong tien chua thue|tien thue suat)[^:\n]*:[ \t]*([\d.,]+)")
    vat_amount_raw = _search(r"(?:tien thue gtgt|thue gtgt)[^:\n]*:[ \t]*([\d.,]+)")
    total_raw = _search(r"tong (?:cong )?(?:tien )?thanh toan[^:\n]*:[ \t]*([\d.,]+)")

    subtotal = parse_vnd(subtotal_raw) if subtotal_raw else None
    vat_amount = parse_vnd(vat_amount_raw) if vat_amount_raw else None
    total_amount = parse_vnd(total_raw) if total_raw else None

    items = _extract_table_lines(full_text)
    lines = [
        InvoiceLine(
            description=it["description"],
            quantity=it["quantity"],
            unit_price=it["unit_price"],
            amount=it["amount"],
            vat_rate=it["vat_rate"],
            vat_label=it["vat_label"],
            confidence=0.95,
        )
        for it in items
    ]

    fields_map = {
        "seller_name": seller_name,
        "seller_tax_id": seller_tax_id,
        "invoice_symbol": invoice_symbol,
        "invoice_number": invoice_number,
        "invoice_date": invoice_date,
        "subtotal": subtotal,
        "vat_amount": vat_amount,
        "total_amount": total_amount,
    }
    field_conf = {name: (0.95 if _present(fields_map[name]) else 0.0) for name in HEADER_FIELDS}

    if not lines:
        field_conf = {name: 0.0 for name in HEADER_FIELDS}

    return Invoice(
        seller_name=seller_name,
        seller_tax_id=seller_tax_id,
        buyer_name=buyer_name,
        buyer_tax_id=buyer_tax_id,
        invoice_number=invoice_number,
        invoice_symbol=invoice_symbol,
        invoice_date=invoice_date,
        subtotal=subtotal,
        vat_amount=vat_amount,
        total_amount=total_amount,
        lines=lines,
        field_conf=field_conf,
        source="pdf_text",
    )
