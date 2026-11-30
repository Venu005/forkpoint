import pytest

from retry import retry


def test_succeeds_after_failures():
    calls = []

    @retry(times=3)
    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("try again")
        return "ok"

    assert flaky() == "ok"
    assert len(calls) == 3


def test_reraises_last_error():
    @retry(times=2)
    def broken():
        raise TimeoutError("still down")

    with pytest.raises(TimeoutError, match="still down"):
        broken()


def test_keeps_metadata_and_arguments():
    @retry(times=1)
    def add(a, b=0):
        """Add things."""
        return a + b

    assert add(2, b=3) == 5
    assert add.__name__ == "add"
    assert add.__doc__ == "Add things."


def test_invalid_times():
    with pytest.raises(ValueError):
        retry(times=0)
