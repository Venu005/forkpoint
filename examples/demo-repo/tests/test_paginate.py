import pytest
from paginate import page_count, paginate

ITEMS = [f"item-{i}" for i in range(1, 26)]  # 25 items


def test_first_page() -> None:
    assert paginate(ITEMS, 1, 10) == ITEMS[:10]


def test_last_page_is_partial() -> None:
    assert paginate(ITEMS, 3, 10) == ITEMS[20:]


def test_page_past_the_end_is_empty() -> None:
    assert paginate(ITEMS, 4, 10) == []


def test_page_count() -> None:
    assert page_count(25, 10) == 3
    assert page_count(0, 10) == 1


def test_invalid_page() -> None:
    with pytest.raises(ValueError, match="positive"):
        paginate(ITEMS, 0)
