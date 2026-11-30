import asyncio
from typing import Literal

import pytest

from forkpoint.errors import ToolError
from forkpoint.models import ToolCall
from forkpoint.tools import raw_tool
from forkpoint.tools.registry import Tool, ToolRegistry, tool, truncate_output


@tool
def add(a: int, b: int = 1) -> int:
    """Add two integers.

    Args:
        a: First number.
        b: Second number.
    """
    return a + b


@tool(name="shout")
async def shout_text(text: str, style: Literal["upper", "title"] = "upper") -> str:
    """Change the case of some text."""
    await asyncio.sleep(0)
    return text.upper() if style == "upper" else text.title()


@tool
def explode() -> str:
    """Always fails."""
    raise RuntimeError("kaboom")


def call(name: str, **arguments: object) -> ToolCall:
    return ToolCall(id="c1", name=name, arguments=dict(arguments))


def test_schema_from_type_hints_and_docstring() -> None:
    spec = add.spec
    assert spec.name == "add"
    assert spec.description == "Add two integers."
    schema = spec.input_schema
    assert schema["type"] == "object"
    assert schema["required"] == ["a"]
    assert schema["properties"]["a"]["type"] == "integer"
    assert schema["properties"]["a"]["description"] == "First number."
    assert schema["properties"]["b"]["default"] == 1
    assert schema["additionalProperties"] is False
    assert "title" not in schema


def test_custom_name_and_literal_enum() -> None:
    assert shout_text.name == "shout"
    assert shout_text.spec.input_schema["properties"]["style"]["enum"] == ["upper", "title"]


def test_tool_without_docstring_rejected() -> None:
    def nodoc(x: int) -> int:
        return x

    with pytest.raises(ValueError, match="docstring"):
        tool(nodoc)


def test_tool_without_annotations_rejected() -> None:
    def untyped(x):  # type: ignore[no-untyped-def]
        """Untyped."""
        return x

    with pytest.raises(TypeError, match="annotation"):
        tool(untyped)


def test_registry_specs_sorted_and_duplicates_rejected() -> None:
    registry = ToolRegistry([shout_text, add])
    assert [s.name for s in registry.specs()] == ["add", "shout"]
    with pytest.raises(ValueError, match="already registered"):
        registry.register(add)
    assert registry.get("add") is add
    assert "add" in registry
    assert len(registry) == 2


async def test_execute_sync_and_async_tools() -> None:
    registry = ToolRegistry([add, shout_text])
    result = await registry.execute(call("add", a=2, b=3))
    assert result.content == "5"
    assert result.is_error is False
    assert result.tool_call_id == "c1"
    shouted = await registry.execute(call("shout", text="hi there", style="title"))
    assert shouted.content == "Hi There"


async def test_validation_error_is_reported_to_model() -> None:
    registry = ToolRegistry([add])
    result = await registry.execute(call("add", a="not a number"))
    assert result.is_error
    assert "a" in result.content
    assert "Invalid arguments" in result.content


async def test_extra_arguments_rejected() -> None:
    result = await ToolRegistry([add]).execute(call("add", a=1, zzz=2))
    assert result.is_error
    assert "zzz" in result.content


async def test_unknown_tool_lists_available() -> None:
    result = await ToolRegistry([add]).execute(call("nope"))
    assert result.is_error
    assert "Unknown tool 'nope'" in result.content
    assert "add" in result.content


async def test_parse_error_reported_without_running() -> None:
    bad = ToolCall(id="c9", name="add", parse_error="arguments are not valid JSON")
    result = await ToolRegistry([add]).execute(bad)
    assert result.is_error
    assert "not valid JSON" in result.content


async def test_exception_becomes_error_result() -> None:
    result = await ToolRegistry([explode]).execute(call("explode"))
    assert result.is_error
    assert result.content == "RuntimeError: kaboom"


async def test_non_string_results_serialised_as_json() -> None:
    @tool
    def info() -> dict[str, object]:
        """Return a mapping."""
        return {"b": 2, "a": [1]}

    result = await ToolRegistry([info]).execute(call("info"))
    assert result.content == '{"a": [1], "b": 2}'


def test_truncate_output_keeps_head_and_tail() -> None:
    text = "A" * 100 + "B" * 100
    out = truncate_output(text, 50)
    assert out.startswith("A" * 35)
    assert out.endswith("B" * 15)
    assert "150 characters truncated" in out
    assert truncate_output("short", 50) == "short"


async def test_registry_truncates_long_results() -> None:
    @tool
    def big() -> str:
        """Return a lot of text."""
        return "x" * 1000

    result = await ToolRegistry([big], max_output_chars=100).execute(call("big"))
    assert len(result.content) < 200
    assert "truncated" in result.content


async def test_tool_error_message_shown_verbatim() -> None:
    @tool
    def picky() -> str:
        """Always complains."""
        raise ToolError("old_text not found in a.py")

    result = await ToolRegistry([picky]).execute(call("picky"))
    assert result.is_error
    assert result.content == "old_text not found in a.py"


async def test_raw_tools_take_the_arguments_dict() -> None:
    async def handler(arguments: dict[str, object]) -> str:
        if arguments.get("boom"):
            raise ToolError("server said no")
        if arguments.get("crash"):
            raise RuntimeError("connection lost")
        return f"got {sorted(arguments)}"

    schema = {"type": "object", "title": "X", "properties": {"q": {"type": "string", "title": "Q"}}}
    remote = raw_tool("remote", "A remote tool.", schema, handler)
    assert remote.spec.input_schema == {"type": "object", "properties": {"q": {"type": "string"}}}
    registry = ToolRegistry([remote])
    assert (await registry.execute(call("remote", q="x", n=1))).content == "got ['n', 'q']"
    assert (await registry.execute(call("remote", boom=True))).content == "server said no"
    crashed = await registry.execute(call("remote", crash=True))
    assert crashed.is_error
    assert crashed.content == "RuntimeError: connection lost"


def test_tool_needs_a_schema_source() -> None:
    with pytest.raises(ValueError, match="input_model or a raw_schema"):
        Tool(name="x", description="d", input_model=None, func=lambda: None)
