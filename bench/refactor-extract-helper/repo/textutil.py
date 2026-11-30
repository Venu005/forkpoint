import re


def clean_title(text: str) -> str:
    """Trimmed, single-spaced, title-cased."""
    text = text.strip()
    text = re.sub(r"\s+", " ", text)
    return text.title()


def clean_tag(text: str) -> str:
    """Trimmed, single-spaced, lower-cased, spaces as dashes."""
    text = text.strip()
    text = re.sub(r"\s+", " ", text)
    return text.lower().replace(" ", "-")
