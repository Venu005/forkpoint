BASE_FEE = 5.0
PER_EXTRA_KG = 2.5


def shipping_cost(weight_kg: float) -> float:
    """Flat fee for the first kilogram, then a rate per extra kilogram."""
    if weight_kg <= 1:
        return BASE_FEE
    return BASE_FEE + (weight_kg - 1) * PER_EXTRA_KG
