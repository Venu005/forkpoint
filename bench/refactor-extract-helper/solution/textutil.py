import re


def _normalize(text: str) -> str:
    """Trim and collapse runs of whitespace to single spaces."""
    return re.sub(r"\s+", " ", text.strip())


def clean_title(text: str) -> str:
    """Trimmed, single-spaced, title-cased."""
    return _normalize(text).title()


def clean_tag(text: str) -> str:
    """Trimmed, single-spaced, lower-cased, spaces as dashes."""
    return _normalize(text).lower().replace(" ", "-")
