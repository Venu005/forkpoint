import re

_PATTERN = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")


def parse_duration(text: str) -> int:
    """Parse durations like "1h30m", "45s" or "2h5s" into seconds.

    Units are h, m and s, each at most once and in that order.
    Raise ValueError for anything else (including an empty string).
    """
    match = _PATTERN.match(text)
    if not text or not match:
        raise ValueError(f"invalid duration: {text!r}")
    hours, minutes, seconds = (int(g) if g else 0 for g in match.groups())
    return hours * 3600 + minutes * 60 + seconds
