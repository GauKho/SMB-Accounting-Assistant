"""Vietnamese period phrases -> date ranges (spec 5.2)."""
from datetime import date

import pytest

from core.periods import DateRange, normalize_period

TODAY = date(2026, 12, 14)  # Monday

CASES = [
    ("hôm nay", "2026-12-14", "2026-12-14"), ("hom qua", "2026-12-13", "2026-12-13"),
    ("tuần này", "2026-12-14", "2026-12-20"), ("tuần trước", "2026-12-07", "2026-12-13"),
    ("tháng này", "2026-12-01", "2026-12-31"), ("Tháng trước", "2026-11-01", "2026-11-30"),
    ("tháng 3", "2026-03-01", "2026-03-31"), ("tháng 2/2028", "2028-02-01", "2028-02-29"),
    ("tháng 11 năm 2025", "2025-11-01", "2025-11-30"),
    ("quý này", "2026-10-01", "2026-12-31"), ("quý trước", "2026-07-01", "2026-09-30"),
    ("quý 3", "2026-07-01", "2026-09-30"), ("quy 1/2027", "2027-01-01", "2027-03-31"),
    ("năm nay", "2026-01-01", "2026-12-31"), ("năm ngoái", "2025-01-01", "2025-12-31"),
    ("năm trước", "2025-01-01", "2025-12-31"), ("năm 2024", "2024-01-01", "2024-12-31"),
    ("7 ngày qua", "2026-12-08", "2026-12-14"), ("30 ngày gần đây", "2026-11-15", "2026-12-14"),
    ("từ 01/11 đến 15/11", "2026-11-01", "2026-11-15"),
    ("từ 20/12/2025 đến 05/01/2026", "2025-12-20", "2026-01-05"),
    ("6 tháng cuối năm 2026", "2026-07-01", "2026-12-31"), ("6 tháng đầu năm", "2026-01-01", "2026-06-30"),
    ("nửa cuối năm 2025", "2025-07-01", "2025-12-31"), ("trong năm 2026", "2026-01-01", "2026-12-31"),
    ("mỗi tháng năm 2026", "2026-01-01", "2026-12-31"), ("cả năm nay", "2026-01-01", "2026-12-31"),
    ("trong tháng 3", "2026-03-01", "2026-03-31"),
]


@pytest.mark.parametrize("text,start,end", CASES)
def test_phrases(text, start, end):
    r = normalize_period(text, TODAY)
    assert (r.date_from, r.date_to) == (start, end)


def test_month_without_year_after_current_month_means_last_year():
    r = normalize_period("tháng 12", date(2027, 3, 10))
    assert (r.date_from, r.date_to) == ("2026-12-01", "2026-12-31")


def test_last_month_in_january():
    r = normalize_period("tháng trước", date(2027, 1, 5))
    assert (r.date_from, r.date_to) == ("2026-12-01", "2026-12-31")


def test_last_quarter_in_q1():
    r = normalize_period("quý trước", date(2027, 2, 1))
    assert (r.date_from, r.date_to) == ("2026-10-01", "2026-12-31")


@pytest.mark.parametrize("text", ["dạo này", "tháng 13", "quý 5", "từ 15/11 đến 01/11"])
def test_unknown_returns_none(text):
    assert normalize_period(text, TODAY) is None


def test_text_is_kept():
    assert normalize_period("Tháng trước", TODAY) == DateRange(text="Tháng trước", date_from="2026-11-01", date_to="2026-11-30")


@pytest.mark.parametrize("text,start", [
    ("từ đầu năm nay", "2026-01-01"), ("từ đầu năm", "2026-01-01"), ("đầu năm đến nay", "2026-01-01"),
    ("từ đầu tháng này", "2026-12-01"), ("từ đầu tháng", "2026-12-01"), ("từ đầu quý này", "2026-10-01"),
])
def test_since_start_of_period_until_today(text, start):
    assert normalize_period(text, date(2026, 12, 14)) == DateRange(text=text, date_from=start, date_to="2026-12-14")
