"""9 luật kiểm tra hóa đơn điện tử (spec A.4) — thuần Python.

Khong import MCP / LangGraph / LangChain (core/ thuần).
Tien la int VND; thue suat la phan so (0.1 = 10%).

Cong suat:
- validate(invoice, *, today, settings) -> list[CheckResult]: luon tra du 8 ket
  qua theo thu tu TOTAL_UNREADABLE, LINE_AMOUNT, TOTAL_MATCH, VAT_MATCH,
  VAT_RATE_VALID, TAX_ID_FORMAT, DATE_RANGE, REQUIRED_FIELDS, BUYER_INFO.
- totals_mismatch(invoice) -> bool: TOTAL_MATCH hoac VAT_MATCH lech.
- PATCH_FIELDS / patch_allowed(patch): chi phep sua 'category' va 'note'.

Loi nghiep vu duoc bo cho core/errors.DomainError; module nay khong ngan dia
ngoai (thieu du lieu dau vao khong danh loi loi do loi, de REQUIRED_FIELDS bat).
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from core.schemas import CheckResult, HEADER_FIELDS, Invoice
from config import Settings

# --- Ma loi ---------------------------------------------------------------

CODE_TOTAL_UNREADABLE = "TOTAL_UNREADABLE"
CODE_LINE_AMOUNT = "LINE_AMOUNT"
CODE_TOTAL_MATCH = "TOTAL_MATCH"
CODE_VAT_MATCH = "VAT_MATCH"
CODE_VAT_RATE_VALID = "VAT_RATE_VALID"
CODE_TAX_ID_FORMAT = "TAX_ID_FORMAT"
CODE_DATE_RANGE = "DATE_RANGE"
CODE_REQUIRED_FIELDS = "REQUIRED_FIELDS"
CODE_BUYER_INFO = "BUYER_INFO"

CHECK_ORDER = (
    CODE_TOTAL_UNREADABLE,
    CODE_LINE_AMOUNT,
    CODE_TOTAL_MATCH,
    CODE_VAT_MATCH,
    CODE_VAT_RATE_VALID,
    CODE_TAX_ID_FORMAT,
    CODE_DATE_RANGE,
    CODE_REQUIRED_FIELDS,
    CODE_BUYER_INFO,
)

VALID_VAT_RATES = {0.0, 0.05, 0.08, 0.1}
VALID_VAT_LABELS = {"KCT", "KKKNT"}
TAX_ID_RE = re.compile(r"^\d{10}(-\d{3})?$")
# Nguoi mua: MST (10/13 so) hoac so dinh danh ca nhan 12 so (Dieu 10 khoan 1 diem d ND 254).
BUYER_ID_RE = re.compile(r"^\d{10}(-\d{3})?$|^\d{12}$")

# Ban-le chi can ba truong header nay (spec A.4).
BAN_LE_REQUIRED = ("seller_name", "invoice_date", "total_amount")

# Tat ca loi ngoai TOTAL_UNREADABLE la review; chi TOTAL_UNREADABLE la reject.
SEVERITY_REVIEW = "review"
SEVERITY_REJECT = "reject"

PATCH_FIELDS = frozenset({"category", "note"})


def _present(value) -> bool:
    """Trường có dữ liệu (None va chuoi rong = thieu)."""
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip() != ""
    return True


def _line_computed_total(line) -> int | None:
    """Tien thanh toan cua mot dòng tinh tu unit_price * quantity (neu du du lieu)."""
    if line.unit_price is None or line.quantity is None:
        return None
    return line.unit_price * line.quantity


def _code(results, code: str) -> CheckResult | None:
    for r in results:
        if r.code == code:
            return r
    return None


def _check_total_unreadable(invoice: Invoice) -> CheckResult:
    failed = invoice.total_amount is None or invoice.invoice_date is None
    detail = None if not failed else "thieu total_amount hoac invoice_date"
    return CheckResult(
        code=CODE_TOTAL_UNREADABLE,
        failed=failed,
        severity=SEVERITY_REJECT,
        detail=detail,
    )


def _check_line_amount(invoice: Invoice, tolerance_vnd: int) -> CheckResult:
    failed = False
    details = []
    for idx, line in enumerate(invoice.lines):
        stated = line.amount
        computed = _line_computed_total(line)
        if stated is None or computed is None:
            continue  # thieu du lieu dau vao cho dong nay -> khong danh loi
        if abs(computed - stated) > tolerance_vnd:
            failed = True
            details.append(f"dong {idx + 1}: tinh {computed} != ghi {stated}")
    return CheckResult(
        code=CODE_LINE_AMOUNT,
        failed=failed,
        severity=SEVERITY_REVIEW,
        detail="; ".join(details) if details else None,
    )


def _check_total_match(invoice: Invoice, tolerance_vnd: int) -> CheckResult:
    if invoice.subtotal is None or invoice.vat_amount is None or invoice.total_amount is None:
        return CheckResult(code=CODE_TOTAL_MATCH, failed=False, severity=SEVERITY_REVIEW, detail="thieu du lieu tong")
    diff = abs(invoice.subtotal + invoice.vat_amount - invoice.total_amount)
    failed = diff > tolerance_vnd
    detail = None if not failed else f"subtotal + vat_amount ({invoice.subtotal + invoice.vat_amount}) != total_amount ({invoice.total_amount}), lech {diff}"
    return CheckResult(code=CODE_TOTAL_MATCH, failed=failed, severity=SEVERITY_REVIEW, detail=detail)


def _expected_vat(invoice: Invoice) -> int | None:
    """VAT from line rates, rounded once per rate group (KCT/KKKNT lines add 0).

    Falls back to subtotal * invoice.vat_rate when no line carries a rate.
    None when it cannot be computed (a rated line without amount, or no rate anywhere).
    """
    groups: dict[float, int] = {}
    for line in invoice.lines:
        if line.vat_rate is None:
            continue
        if line.amount is None:
            return None
        groups[line.vat_rate] = groups.get(line.vat_rate, 0) + line.amount
    if groups:
        return sum(round(amount * rate) for rate, amount in groups.items())
    if invoice.subtotal is not None and invoice.vat_rate is not None:
        return round(invoice.subtotal * invoice.vat_rate)
    return None


def _check_vat_match(invoice: Invoice, tolerance_vnd: int) -> CheckResult:
    expected = _expected_vat(invoice)
    if expected is None or invoice.vat_amount is None:
        return CheckResult(code=CODE_VAT_MATCH, failed=False, severity=SEVERITY_REVIEW, detail="thieu du lieu thue")
    diff = abs(expected - invoice.vat_amount)
    failed = diff > tolerance_vnd
    detail = None if not failed else f"tien thue theo thue suat = {expected} != vat_amount ({invoice.vat_amount}), lech {diff}"
    return CheckResult(code=CODE_VAT_MATCH, failed=failed, severity=SEVERITY_REVIEW, detail=detail)


def _check_vat_rate_valid(invoice: Invoice) -> CheckResult:
    """Every stated rate (each line, and the header if set) must be valid; KCT/KKKNT lines carry no rate."""
    rates = [line.vat_rate for line in invoice.lines if line.vat_rate is not None]
    if invoice.vat_rate is not None:
        rates.append(invoice.vat_rate)
    if not rates:
        return CheckResult(code=CODE_VAT_RATE_VALID, failed=False, severity=SEVERITY_REVIEW, detail="thieu thue suat")
    bad = sorted({r for r in rates if r not in VALID_VAT_RATES})
    detail = f"thue suat {bad} khong trong {sorted(VALID_VAT_RATES)}" if bad else None
    return CheckResult(code=CODE_VAT_RATE_VALID, failed=bool(bad), severity=SEVERITY_REVIEW, detail=detail)


def _check_tax_id_format(invoice: Invoice) -> CheckResult:
    if not _present(invoice.seller_tax_id):
        return CheckResult(code=CODE_TAX_ID_FORMAT, failed=False, severity=SEVERITY_REVIEW, detail="thieu seller_tax_id")
    failed = TAX_ID_RE.match(str(invoice.seller_tax_id)) is None
    detail = None if not failed else f"MST '{invoice.seller_tax_id}' khong khong dau ^\\d{{10}}(-\\d{{3}})?$"
    return CheckResult(code=CODE_TAX_ID_FORMAT, failed=failed, severity=SEVERITY_REVIEW, detail=detail)


def _check_date_range(invoice: Invoice, today: date, max_age_days: int) -> CheckResult:
    if not _present(invoice.invoice_date):
        return CheckResult(code=CODE_DATE_RANGE, failed=False, severity=SEVERITY_REVIEW, detail="thieu invoice_date")
    try:
        invoice_date = date.fromisoformat(str(invoice.invoice_date))
    except ValueError:
        return CheckResult(
            code=CODE_DATE_RANGE,
            failed=True,
            severity=SEVERITY_REVIEW,
            detail=f"invoice_date '{invoice.invoice_date}' khong dinh dang ISO YYYY-MM-DD",
        )
    oldest = today - timedelta(days=max_age_days)
    if invoice_date > today:
        detail = f"ngay {invoice_date} o tuong lai (hien tai {today})"
    elif invoice_date < oldest:
        detail = f"ngay {invoice_date} cu hon {max_age_days} ngay so voi {today}"
    else:
        detail = None
    return CheckResult(code=CODE_DATE_RANGE, failed=detail is not None, severity=SEVERITY_REVIEW, detail=detail)


def _check_required_fields(invoice: Invoice) -> CheckResult:
    if invoice.doc_type == "ban_le":
        required = BAN_LE_REQUIRED
    else:
        required = HEADER_FIELDS
    missing = [f for f in required if not _present(getattr(invoice, f))]
    if invoice.doc_type != "ban_le" and len(invoice.lines) == 0:
        missing.append("<it nhat 1 dong hang>")
    failed = len(missing) > 0
    detail = None if not failed else "thieu: " + ", ".join(missing)
    return CheckResult(code=CODE_REQUIRED_FIELDS, failed=failed, severity=SEVERITY_REVIEW, detail=detail)


def _check_buyer_info(invoice: Invoice, shop_tax_id: str) -> CheckResult:
    # detail khong bao gio chua day so: no duoc hien thi va ghi log.
    buyer = re.sub(r"\s", "", str(invoice.buyer_tax_id or ""))
    shop = re.sub(r"\D", "", shop_tax_id or "")
    if not buyer:
        detail, failed = "thieu ma so nguoi mua: khong du dieu kien hach toan chi phi (Phu luc ND 254, muc 4)", True
    elif not BUYER_ID_RE.match(buyer):
        detail, failed = "ma so nguoi mua sai dinh dang", True
    elif shop and re.sub(r"\D", "", buyer) != shop:
        detail, failed = "ma so nguoi mua khac SHOP_TAX_ID", True
    elif not shop:
        detail, failed = "chua khai SHOP_TAX_ID: chi kiem tra co/khong", False
    else:
        detail, failed = None, False
    return CheckResult(code=CODE_BUYER_INFO, failed=failed, severity=SEVERITY_REVIEW, detail=detail)


def validate(invoice: Invoice, *, today: date, settings: Settings) -> list[CheckResult]:
    """Chay du 9 luat kiem tra, tra ket qua theo thu tu CHECK_ORDER.

    Chi TOTAL_UNREADABLE co severity 'reject' (thieu total_amount hoac
    invoice_date); con lai 'review'. Thieu du lieu dau vao cua mot luat
    (vd: vat_amount) khong danh loi luat do; de REQUIRED_FIELDS bat.
    """
    results: list[CheckResult] = [
        _check_total_unreadable(invoice),
        _check_line_amount(invoice, settings.line_tolerance_vnd),
        _check_total_match(invoice, settings.line_tolerance_vnd),
        _check_vat_match(invoice, settings.vat_tolerance_vnd),
        _check_vat_rate_valid(invoice),
        _check_tax_id_format(invoice),
        _check_date_range(invoice, today, settings.invoice_max_age_days),
        _check_required_fields(invoice),
        _check_buyer_info(invoice, settings.shop_tax_id),
    ]
    # Luon du dung 9 ket qua theo thu tu dinh nghia (co the mot luat kiem tra
    # bi bo qua vi thieu du lieu, nhung vi tri trong danh sach duoc giu nguyen).
    assert [r.code for r in results] == list(CHECK_ORDER)
    return results


def totals_mismatch(invoice: Invoice) -> bool:
    """True neu TOTAL_MATCH hoac VAT_MATCH lech (dung ngiau mac dinh 1 dong)."""
    total_match = _check_total_match(invoice, 1)
    vat_match = _check_vat_match(invoice, 1)
    return bool(total_match.failed or vat_match.failed)


def patch_allowed(patch: dict) -> bool:
    """Chi cho phep sua cac khoa trong PATCH_FIELDS ('category', 'note')."""
    return all(key in PATCH_FIELDS for key in patch)
