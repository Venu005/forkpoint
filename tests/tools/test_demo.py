import pytest

from forkpoint.models import ToolCall
from forkpoint.tools import ToolRegistry
from forkpoint.tools.demo import DEMO_TOOLS, calculator, current_time


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("2 + 3 * 4", "14"),
        ("(1 + 2) ** 3", "27"),
        ("7 / 2", "3.5"),
        ("-5 // 2", "-3"),
        ("10 % 4", "2"),
    ],
)
def test_calculator(expression: str, expected: str) -> None:
    assert calculator.func(expression) == expected


@pytest.mark.parametrize(
    "expression", ["__import__('os').system('ls')", "x + 1", "'a' * 3", "2 ** 100000", "[1, 2]"]
)
async def test_calculator_rejects_unsafe_or_unsupported(expression: str) -> None:
    result = await ToolRegistry(DEMO_TOOLS).execute(
        ToolCall(id="c", name="calculator", arguments={"expression": expression})
    )
    assert result.is_error


def test_current_time_is_iso_utc() -> None:
    assert current_time.func().endswith("+00:00")
