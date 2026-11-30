import csv
import io


def summarize_sales(csv_text: str) -> dict[str, float]:
    """Total ``amount`` per ``category`` from CSV text with a header row."""
    reader = csv.reader(io.StringIO(csv_text))
    header = next(reader)
    next(reader)  # skip header
    category_col = header.index("category")
    amount_col = header.index("amount")
    totals: dict[str, float] = {}
    for row in reader:
        if not row:
            continue
        category = row[category_col]
        totals[category] = round(totals.get(category, 0.0) + float(row[amount_col]), 2)
    return totals
