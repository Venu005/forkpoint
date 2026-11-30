import re


def slugify(text: str) -> str:
    """URL-friendly slug: lower-case, punctuation dropped, words joined by single dashes."""
    text = text.lower()
    text = re.sub(r"[^a-z0-9\s-]", "", text)
    text = re.sub(r"[\s-]+", "-", text)
    return text.strip("-")
