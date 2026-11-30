def shipping_cost(weight_kg: float) -> float:
    """4.00 up to 1 kg, then 1.50 per started extra kilogram."""
    if weight_kg <= 1:
        return 4.0
    extra = int(weight_kg - 1) + (0 if (weight_kg - 1).is_integer() else 1)
    return 4.0 + 1.5 * extra
