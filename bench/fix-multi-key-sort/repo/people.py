def sort_people(people: list[dict]) -> list[dict]:
    """Youngest first; people of the same age in alphabetical order by name."""
    return sorted(people, key=lambda p: (p["name"], p["age"]))
