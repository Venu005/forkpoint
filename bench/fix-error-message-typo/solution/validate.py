import re

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.IGNORECASE)


def validate_email(address: str) -> str:
    """Return the address lower-cased, or raise ValueError."""
    if not EMAIL.match(address):
        raise ValueError(f"Invalid email address: {address!r}")
    return address.lower()
