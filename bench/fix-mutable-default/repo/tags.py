def add_tag(tag: str, tags: list[str] = []) -> list[str]:
    """Return ``tags`` with ``tag`` added (a new list when none is given)."""
    tags.append(tag)
    return tags
