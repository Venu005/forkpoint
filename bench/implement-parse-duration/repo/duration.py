def parse_duration(text: str) -> int:
    """Parse durations like "1h30m", "45s" or "2h5s" into seconds.

    Units are h, m and s, each at most once and in that order.
    Raise ValueError for anything else (including an empty string).
    """
    raise NotImplementedError
