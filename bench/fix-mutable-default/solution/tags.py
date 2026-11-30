def add_tag(tag: str, tags: list[str] | None = None) -> list[str]:
    """Return ``tags`` with ``tag`` added (a new list when none is given)."""
    tags = [] if tags is None else tags
    tags.append(tag)
    return tags
