from datetime import date, timedelta


def business_days(start: date, end: date) -> int:
    """Weekdays (Mon-Fri) between ``start`` and ``end``, both inclusive."""
    if end < start:
        return 0
    days = (end - start).days
    return sum(1 for i in range(days + 1) if (start + timedelta(days=i)).weekday() < 5)
