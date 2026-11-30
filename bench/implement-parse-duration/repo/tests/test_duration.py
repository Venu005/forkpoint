import pytest

from duration import parse_duration


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("45s", 45), ("2m", 120), ("1h30m", 5400), ("1h1m1s", 3661), ("2h5s", 7205)],
)
def test_valid(text, seconds):
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "abc", "10", "5x", "1m1h", "1h1h"])
def test_invalid(text):
    with pytest.raises(ValueError):
        parse_duration(text)
