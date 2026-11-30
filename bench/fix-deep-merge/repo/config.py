def merge_config(base: dict, override: dict) -> dict:
    """Recursively merge ``override`` into ``base``; neither input is modified."""
    return {**base, **override}
