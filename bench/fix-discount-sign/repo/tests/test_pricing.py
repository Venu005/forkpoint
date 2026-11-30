import pytest

from pricing import apply_discount


def test_twenty_percent():
    assert apply_discount(100, 20) == 80.0


def test_no_discount():
    assert apply_discount(19.99, 0) == 19.99


def test_free():
    assert apply_discount(50, 100) == 0.0


def test_rounding():
    assert apply_discount(9.99, 15) == 8.49


def test_invalid_percent():
    with pytest.raises(ValueError):
        apply_discount(10, 120)
