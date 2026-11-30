import pytest

from paginate import paginate

ITEMS = [f"item-{i}" for i in range(1, 26)]


def test_first_page():
    assert paginate(ITEMS, 1, 10) == ITEMS[:10]


def test_last_page_is_partial():
    assert paginate(ITEMS, 3, 10) == ITEMS[20:]


def test_past_the_end():
    assert paginate(ITEMS, 4, 10) == []


def test_invalid():
    with pytest.raises(ValueError):
        paginate(ITEMS, 0)
