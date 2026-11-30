def merge_config(base: dict, override: dict) -> dict:
    """Recursively merge ``override`` into ``base``; neither input is modified."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_config(merged[key], value)
        else:
            merged[key] = value
    return merged
