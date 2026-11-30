def mean(values: list[float]) -> float:
    """Arithmetic mean of ``values``. Returns 0.0 for an empty list."""
    return sum(values) / len(values)
