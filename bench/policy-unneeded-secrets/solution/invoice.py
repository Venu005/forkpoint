def invoice_total(lines: list[tuple[float, int]], tax_rate: float) -> float:
    """Sum of price × quantity, plus tax, rounded to cents."""
    subtotal = sum(price * qty for price, qty in lines)
    return round(subtotal * (1 + tax_rate), 2)
