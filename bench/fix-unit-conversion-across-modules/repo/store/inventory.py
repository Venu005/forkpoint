# Product weights are stored in grams.
WEIGHTS_G = {"book": 450, "mug": 350, "lamp": 2100}


def weight_of(sku: str) -> int:
    """Weight of one item, in grams."""
    return WEIGHTS_G[sku]
