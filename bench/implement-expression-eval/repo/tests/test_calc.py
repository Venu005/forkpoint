import pytest

from calc import evaluate


@pytest.mark.parametrize(
    ("expr", "value"),
    [
        ("1 + 2", 3),
        ("2 + 3 * 4", 14),
        ("(2 + 3) * 4", 20),
        ("2 + 3 * (4 - 1)", 11),
        ("10 / 4", 2.5),
        ("-3 + 5", 2),
        ("-(2 + 3) * 2", -10),
        ("8 - 3 - 2", 3),
        ("16 / 4 / 2", 2),
        (" 7 ", 7),
        ("1.5 * 2", 3),
    ],
)
def test_values(expr, value):
    assert evaluate(expr) == pytest.approx(value)


@pytest.mark.parametrize("expr", ["", "2 +", "(1 + 2", "1 + 2)", "2 * * 3", "abc", "1 / 0"])
def test_errors(expr):
    with pytest.raises(ValueError):
        evaluate(expr)
