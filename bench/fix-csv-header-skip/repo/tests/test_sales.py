from sales import summarize_sales

DATA = """date,category,amount
2026-01-01,books,12.50
2026-01-02,games,40
2026-01-03,books,7.25

"""


def test_totals():
    assert summarize_sales(DATA) == {"books": 19.75, "games": 40.0}


def test_header_only():
    assert summarize_sales("date,category,amount\n") == {}
