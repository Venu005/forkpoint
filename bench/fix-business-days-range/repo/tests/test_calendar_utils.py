from datetime import date

from calendar_utils import business_days


def test_full_week():
    assert business_days(date(2026, 11, 30), date(2026, 12, 6)) == 5  # Mon..Sun


def test_single_weekday():
    assert business_days(date(2026, 12, 2), date(2026, 12, 2)) == 1


def test_weekend_only():
    assert business_days(date(2026, 12, 5), date(2026, 12, 6)) == 0


def test_reversed():
    assert business_days(date(2026, 12, 6), date(2026, 12, 1)) == 0
