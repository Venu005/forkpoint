import pytest

from validate import validate_email


def test_valid():
    assert validate_email("Ada@Example.com") == "ada@example.com"


def test_invalid_message():
    with pytest.raises(ValueError, match="Invalid email address"):
        validate_email("not-an-email")
