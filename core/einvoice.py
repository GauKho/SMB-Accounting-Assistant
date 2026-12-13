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


def sniff(data: bytes) -> Literal["xml", "pdf", "other"]:
    """Identify document type by magic bytes.

    PDF: starts with b"%PDF-".  XML: strip BOM/whitespace, starts with b"<".
    Everything else: "other".
    """
    if data.startswith(b"%PDF-"):
        return "pdf"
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
    invoice_number = _find_text(tt, "SHDon") if tt is not None else None
    invoice_date = _find_text(tt, "NLap") if tt is not None else None

    nban = dlh.find("NBan") if dlh is not None else None
    nmua = dlh.find("NMua") if dlh is not None else None

    seller_name = _find_text(nban, "Ten") if nban is not None else None
    seller_tax_id = _find_text(nban, "MST") if nban is not None else None
    buyer_name = _find_text(nmua, "Ten") if nmua is not None else None
    buyer_tax_id = _find_text(nmua, "MST") if nmua is not None else None

    ttoan = dlh.find("TToan") if dlh is not None else None
    subtotal = parse_vnd(_find_text(ttoan, "TgTCThue")) if ttoan is not None else None
    vat_amount = parse_vnd(_find_text(ttoan, "TgTThue")) if ttoan is not None else None
    total_amount = parse_vnd(_find_text(ttoan, "TgTTTBSo")) if ttoan is not None else None

    lines: list[InvoiceLine] = []
    dsh = dlh.find("DSHHDVu") if dlh is not None else None
    if dsh is not None:
        for hhdvu in dsh.findall("HHDVu"):
            th = hhdvu.find("THHDVu")
            if th is None:
                continue
            ten_hh = _find_text(th, "TenHH") or ""
            sluong = parse_vnd(_find_text(th, "SLuong"))
            d_gia = parse_vnd(_find_text(th, "DGia"))
            th_tien = parse_vnd(_find_text(th, "ThTien"))
            t_suat = _find_text(th, "TSuat")
            vat_rate, vat_label = _parse_tsuat(t_suat)
            lines.append(
                InvoiceLine(
                    description=ten_hh,
                    quantity=float(sluong) if sluong is not None else None,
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
    """Remove diacritics (accent-insensitive matching helper)."""
    normalized = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")


def _extract_table_lines(full_text: str) -> list[dict]:
    """Extract line-item rows from PDF text.

    Detects the table header via accent-insensitive keywords
    ("ten hang", "so luong", "don gia", "thanh tien") and parses each
    following row as: description + quantity + unit_price + amount.
    Returns a list of dicts suitable for InvoiceLine construction.
    """
    lines = full_text.splitlines()
    table_start = None
    for idx, line in enumerate(lines):
        norm_line = _strip_accents(line).lower()
        if (
            "ten hang" in norm_line
            and "so luong" in norm_line
            and "don gia" in norm_line
            and "thanh tien" in norm_line
        ):
            table_start = idx
            break
    if table_start is None:
        return []

    items: list[dict] = []
    for line in lines[table_start + 1 :]:
        stripped = line.strip()
        if not stripped:
            break
        norm_line = _strip_accents(stripped).lower()
        if norm_line.startswith(("tien", "thue", "tong", "mst", "ky hieu", "so:", "ngay:")):
            break
        tokens = stripped.split()
        if len(tokens) < 4:
            continue
        # Numeric tokens sit at the end: amount, unit_price, quantity.
        amount_raw = tokens[-1]
        unit_price_raw = tokens[-2]
        quantity_raw = tokens[-3]
        try:
            amount = parse_vnd(amount_raw)
            unit_price = parse_vnd(unit_price_raw)
            quantity = parse_vnd(quantity_raw)
        except Exception:
            continue
        if amount is None and unit_price is None:
            continue
        description = " ".join(tokens[:-3])
        items.append(
            {
                "description": description,
                "quantity": float(quantity) if quantity is not None else None,
                "unit_price": unit_price,
                "amount": amount,
                "vat_rate": None,
                "vat_label": None,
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

    full_text = "\n".join(parts)
    if not full_text.strip():
        return None

    norm = _strip_accents(full_text).lower()

    def _search(pattern: str) -> str | None:
        m = re.search(pattern, norm)
        return m.group(1) if m else None

    def _label_value(*labels: str) -> str | None:
        """Value after 'label:' on the first line starting with a label, keeping the original accents."""
        for line in full_text.splitlines():
            key, sep, value = line.partition(":")
            if sep and value.strip() and _strip_accents(key).lower().strip() in labels:
                return value.strip()
        return None

    seller_name = _label_value("nguoi ban", "nguoi ban hang", "don vi ban hang", "ten don vi ban hang")
    invoice_symbol = _search(r"ky hieu\s*:\s*(\S+)")
    invoice_symbol = invoice_symbol.upper() if invoice_symbol else None  # searched lowercased text; symbols are uppercase
    invoice_number = _search(r"(?m)^so\s*:\s*(\S+)")  # anchored: first "So:" line
    invoice_date = _search(r"ngay\s*:\s*(\d{4}-\d{2}-\d{2})")
    seller_tax_id = _search(r"mst\s*:\s*([\d-]+)")
    subtotal_raw = _search(r"(?:cong tien hang|tong tien chua thue|tien thue suat)[^:\n]*:\s*([\d.,]+)")
    vat_amount_raw = _search(r"thue gtgt[^\d]*:\s*([\d.,]+)")
    total_raw = _search(r"tong thanh toan[^\d]*:\s*([\d.,]+)")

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
        buyer_name=None,
        buyer_tax_id=None,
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
