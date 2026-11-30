"""Split a list into pages."""


def paginate(items: list[str], page: int, per_page: int = 10) -> list[str]:
    """Return the items on ``page`` (pages start at 1)."""
    if page < 1 or per_page < 1:
        raise ValueError("page and per_page must be positive")
    start = page * per_page
    return items[start : start + per_page]


def page_count(total: int, per_page: int = 10) -> int:
    """How many pages ``total`` items need."""
    return max(1, -(-total // per_page))
