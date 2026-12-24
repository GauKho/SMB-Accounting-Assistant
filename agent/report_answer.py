"""Dinh dang bang ket qua va kiem so trong cau tra loi nhanh SQL (spec 5.5). Ham thuan."""

from __future__ import annotations

import re

ANSWER_MAX_ROWS = 3
TABLE_MAX_ROWS = 20
_SCALE = {"nghìn": 1_000, "ngàn": 1_000, "triệu": 1_000_000, "tỷ": 1_000_000_000}
# 1.250.000 | 182 ; phan thap phan sau dau phay ; don vi tuy chon
_NUM_RE = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?\s*(%|nghìn|ngàn|triệu|tỷ)?", re.IGNORECASE)
_DATE_RE = re.compile(r"\d{4}-\d{2}(-\d{2})?")


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def format_cell(column: str, value) -> str:
    if value is None:
        return "-"
    if _is_num(value):
        if column.endswith("_dong"):
            return f"{round(value):,}".replace(",", ".") + " ₫"
        if column.endswith("_ti_le"):
            return f"{value * 100:.1f}".replace(".", ",") + "%"
        if isinstance(value, float):
            return (str(int(value)) if value.is_integer() else f"{value:g}").replace(".", ",")
    return str(value)


# columns a query can return straight from v_entries / v_invoice_items (db/schema.sql)
VIEW_HEADERS = {"id": "Mã bút toán", "entry_id": "Mã bút toán", "entry_date": "Ngày", "category": "Danh mục",
                "vendor": "Nhà cung cấp", "subtotal": "Tiền trước thuế", "vat_amount": "Tiền thuế",
                "total_amount": "Tổng tiền", "description": "Mặt hàng", "quantity": "Số lượng",
                "unit_price": "Đơn giá", "amount": "Thành tiền", "vat_rate": "Thuế suất"}


def header(column: str) -> str:
    """Column title for people: tổng_chi_tháng_này_dong -> 'Tổng chi tháng này (₫)'."""
    if column in VIEW_HEADERS:
        return VIEW_HEADERS[column]
    name, unit = column, ""
    if name.endswith("_dong"):
        name, unit = name[:-5], " (₫)"
    elif name.endswith("_ti_le"):
        name, unit = name[:-6], " (%)"
    name = name.replace("_", " ").strip()
    return (name[:1].upper() + name[1:] + unit) if name else column


def render_table(columns: list[str], rows: list[list], truncated: bool) -> str:
    shown = [[format_cell(c, v) for c, v in zip(columns, r)] for r in rows[:TABLE_MAX_ROWS]]
    titles = [header(c) for c in columns]
    widths = [max(len(x) for x in col) for col in zip(titles, *shown)]
    lines = [" | ".join(x.ljust(w) for x, w in zip(r, widths)).rstrip() for r in [titles, *shown]]
    rest = len(rows) - len(shown)
    if rest > 0:
        lines.append(f"… còn {'hơn ' if truncated else ''}{rest} dòng")
    return "\n".join(lines)


def result_key(rows: list[list]) -> tuple:
    """Vote key: numeric values only (column names and labels differ between drafts), rows unordered.

    shortcut: a draft that adds extra numeric columns (subtotals) votes apart from one that returns only the
    answer; compare per-row subsets if that splits too many votes.
    """
    def norm(v):
        return round(v, 2) if abs(v) < 1 else round(v)
    keyed = [tuple(sorted(norm(v) for v in r if _is_num(v))) for r in rows]
    if not any(keyed):  # no numbers at all (a list of names): vote on the text
        keyed = [tuple(sorted(str(v) for v in r)) for r in rows]
    return tuple(sorted(keyed))


def is_empty(rows: list[list]) -> bool:
    """Khong dong nao, hoac moi o deu NULL (SUM tren tap rong)."""
    return all(v is None for r in rows for v in r)


def _tokens(text: str) -> list[tuple[float, int, str]]:
    """(gia tri, so chu so thap phan, don vi) cua moi so trong cau."""
    out = []
    for m in _NUM_RE.finditer(text):
        whole, dec, unit = m.group(1), m.group(2) or "", (m.group(3) or "").lower()
        out.append((int(whole.replace(".", "")) + (int(dec) / 10 ** len(dec) if dec else 0), len(dec), unit))
    return out


def _question_values(question: str) -> set[tuple[float, str]]:
    """(gia tri, don vi): "thang 12" chi mien "12", khong mien "12 trieu"."""
    return {(v, unit) for v, _, unit in _tokens(question)}


def _matches(token: tuple[float, int, str], cells: list[float]) -> bool:
    v, d, unit = token
    half = 0.5 * 10 ** -d
    if unit == "%":
        return any(abs(c * 100 - v) <= half + 1e-9 or abs(c - v) <= half + 1e-9 for c in cells)
    scale = _SCALE.get(unit, 1)
    return any(abs(c - v * scale) <= (half * scale if unit else half) + 1e-9 for c in cells)


def numbers_match_table(text: str, columns: list[str], rows: list[list], question: str) -> bool:
    """Moi so trong cau tra loi phai khop mot o cua bang (theo gia tri) hoac co trong cau hoi."""
    cells: list[float] = []
    for r in rows:
        for v in r:
            if _is_num(v):
                cells.append(float(v))
            elif isinstance(v, str) and _DATE_RE.fullmatch(v):  # chi o ngay/thang; "Cty 2026" khong tinh
                cells.extend(float(x) for x in re.findall(r"\d+", v))
    asked = _question_values(question)
    return all((t[0], t[2]) in asked or _matches(t, cells) for t in _tokens(text))


def comment_has_numbers(comment: str, question: str) -> bool:
    """Cau nhan xet (ket qua nhieu dong) khong duoc co so nao ngoai so da co trong cau hoi."""
    asked = _question_values(question)
    return any((t[0], t[2]) not in asked for t in _tokens(comment))
