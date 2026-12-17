"""Vietnamese period phrases ("thang truoc", "quy 3") -> ISO date ranges. Pure, deterministic (spec 5.2)."""

from __future__ import annotations

import calendar
import re
import unicodedata
from datetime import date, timedelta

from pydantic import BaseModel


class DateRange(BaseModel):
    text: str  # the phrase as the user said it
    date_from: str
    date_to: str


def fold_text(text: str) -> str:
    s = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


def _month(y: int, m: int) -> tuple[date, date]:
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def _quarter(y: int, q: int) -> tuple[date, date]:
    return date(y, 3 * q - 2, 1), _month(y, 3 * q)[1]


def _dm(text: str, default_year: int) -> date | None:
    d, m, *y = (int(x) for x in text.split("/"))
    try:
        return date(y[0] if y else default_year, m, d)
    except ValueError:
        return None


def _range(text: str, today: date) -> tuple[date, date] | None:
    t, y = fold_text(text), today.year
    t = re.sub(r"^(?:trong|ca|moi thang|cac thang)\s+(?=nam|thang|quy)", "", t)  # "mỗi tháng năm 2026" = the year
    if t == "hom nay":
        return today, today
    if t == "hom qua":
        d = today - timedelta(days=1)
        return d, d
    if t in ("tuan nay", "tuan truoc"):
        start = today - timedelta(days=today.weekday()) - timedelta(days=7 if t == "tuan truoc" else 0)
        return start, start + timedelta(days=6)
    if t == "thang nay":
        return _month(y, today.month)
    if t == "thang truoc":
        return _month(y, today.month - 1) if today.month > 1 else _month(y - 1, 12)
    if m := re.fullmatch(r"thang (\d{1,2})(?:(?:/| nam )(\d{4}))?", t):
        mm = int(m[1])
        if not 1 <= mm <= 12:
            return None
        year = int(m[2]) if m[2] else (y if mm <= today.month else y - 1)
        return _month(year, mm)
    q_now = (today.month - 1) // 3 + 1
    if t == "quy nay":
        return _quarter(y, q_now)
    if t == "quy truoc":
        return _quarter(y, q_now - 1) if q_now > 1 else _quarter(y - 1, 4)
    if m := re.fullmatch(r"quy (\d)(?:(?:/| nam )(\d{4}))?", t):
        q = int(m[1])
        return _quarter(int(m[2]) if m[2] else y, q) if 1 <= q <= 4 else None
    if m := re.fullmatch(r"(?:tu )?dau (nam|thang|quy)(?: (?:nay|nay den nay|den nay))?", t):
        q0 = (today.month - 1) // 3 * 3 + 1
        start = {"nam": date(y, 1, 1), "thang": today.replace(day=1), "quy": date(y, q0, 1)}[m[1]]
        return start, today
    if t == "nam nay":
        return date(y, 1, 1), date(y, 12, 31)
    if t in ("nam ngoai", "nam truoc"):
        return date(y - 1, 1, 1), date(y - 1, 12, 31)
    if m := re.fullmatch(r"(?:6 thang|nua) (dau|cuoi) nam(?: (nay|\d{4}))?", t):
        year = int(m[2]) if m[2] and m[2] != "nay" else y
        return (date(year, 1, 1), date(year, 6, 30)) if m[1] == "dau" else (date(year, 7, 1), date(year, 12, 31))
    if m := re.fullmatch(r"nam (\d{4})", t):
        return date(int(m[1]), 1, 1), date(int(m[1]), 12, 31)
    if m := re.fullmatch(r"(\d{1,3}) ngay (?:qua|gan day)", t):
        return today - timedelta(days=int(m[1]) - 1), today
    if m := re.fullmatch(r"tu (\d{1,2}/\d{1,2}(?:/\d{4})?) den (\d{1,2}/\d{1,2}(?:/\d{4})?)", t):
        a, b = _dm(m[1], y), _dm(m[2], y)
        return (a, b) if a and b and a <= b else None
    return None


def normalize_period(text: str, today: date) -> DateRange | None:
    """None when the phrase is not understood: the caller asks the user instead of guessing."""
    r = _range(text, today)
    return DateRange(text=text, date_from=r[0].isoformat(), date_to=r[1].isoformat()) if r else None
