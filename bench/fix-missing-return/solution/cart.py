def total_price(items: list[dict]) -> float:
    """Sum of price × quantity for every item, rounded to cents."""
    total = sum(item["price"] * item.get("quantity", 1) for item in items)
    return round(total, 2)
