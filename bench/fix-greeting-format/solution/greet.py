def greet(name: str = "") -> str:
    """'Hello, <name>!' or 'Hello, friend!' when no name is given."""
    return f"Hello, {name.strip() or 'friend'}!"
