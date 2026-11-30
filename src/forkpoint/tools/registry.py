"""Tool definitions and the registry that executes them.

A tool is a typed Python function. Its JSON schema comes from the type hints (via a
generated Pydantic model) and its description from the Google-style docstring, so the
model sees exactly what the code accepts::

    @tool
    def read_file(path: str, max_lines: int = 200) -> str:
        \"\"\"Read a text file.

Args:
            path: File to read, relative to the workspace.
            max_lines: Stop after this many lines.
        \"\"\"
"""

from __future__ import annotations

import asyncio
import inspect
import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, get_type_hints, overload

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

from forkpoint.errors import ToolError
from forkpoint.models import ToolCall, ToolResult, ToolSpec

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

_ARGS_HEADER = re.compile(r"^\s*(Args|Arguments|Parameters):\s*$")
_ARG_LINE = re.compile(r"^\s+(\w+)(?:\s*\([^)]*\))?:\s*(.+)$")
_SECTION = re.compile(r"^\s*\w[\w ]*:\s*$")


def _parse_docstring(doc: str) -> tuple[str, dict[str, str]]:
    """Split a Google-style docstring into (summary, {arg: description})."""
    lines = doc.splitlines()
    summary_lines: list[str] = []
    for line in lines:
        if not line.strip() or _SECTION.match(line):
            break
        summary_lines.append(line.strip())

    args: dict[str, str] = {}
    in_args = False
    current: str | None = None
    for line in lines:
        if _ARGS_HEADER.match(line):
            in_args = True
            continue
        if not in_args:
            continue
        if _SECTION.match(line) and not line.startswith((" ", "\t")):
            break
        if match := _ARG_LINE.match(line):
            current = match.group(1)
            args[current] = match.group(2).strip()
        elif current and line.strip():
            args[current] += " " + line.strip()
    return " ".join(summary_lines), args


def _strip_titles(node: Any) -> Any:
    """Remove Pydantic's auto-generated ``title`` keys; they only add tokens."""
    if isinstance(node, dict):
        cleaned: dict[str, Any] = {}
        for key, value in node.items():
            if key == "title":
                continue
            if key == "properties" and isinstance(value, dict):
                cleaned[key] = {name: _strip_titles(sub) for name, sub in value.items()}
            else:
                cleaned[key] = _strip_titles(value)
        return cleaned
    if isinstance(node, list):
        return [_strip_titles(item) for item in node]
    return node


@dataclass(frozen=True)
class Tool:
    """A callable the model can use.

    Python tools have an ``input_model`` (arguments validated before the call). Raw tools
    (e.g. from MCP servers) have ``input_model=None`` and a ready-made ``raw_schema``; their
    ``func`` is ``async def handler(arguments: dict) -> str`` and validates on its own side.
    """

    name: str
    description: str
    input_model: type[BaseModel] | None
    func: Callable[..., Any]
    raw_schema: dict[str, Any] | None = None
    spec: ToolSpec = field(init=False)

    def __post_init__(self) -> None:
        if self.input_model is not None:
            schema = _strip_titles(self.input_model.model_json_schema())
        elif self.raw_schema is not None:
            schema = _strip_titles(self.raw_schema)
        else:
            raise ValueError(f"tool {self.name!r} needs an input_model or a raw_schema")
        object.__setattr__(
            self,
            "spec",
            ToolSpec(name=self.name, description=self.description, input_schema=schema),
        )


def raw_tool(
    name: str,
    description: str,
    input_schema: dict[str, Any],
    handler: Callable[[dict[str, Any]], Awaitable[Any]],
) -> Tool:
    """A tool defined by a JSON schema and an async handler taking the arguments dict."""
    return Tool(
        name=name, description=description, input_model=None, func=handler, raw_schema=input_schema
    )


def _build_tool(func: Callable[..., Any], name: str | None) -> Tool:
    doc = inspect.getdoc(func)
    if not doc:
        raise ValueError(f"Tool {func.__name__!r} needs a docstring: it becomes the description.")
    summary, arg_docs = _parse_docstring(doc)

    hints = get_type_hints(func)
    fields: dict[str, Any] = {}
    for param in inspect.signature(func).parameters.values():
        if param.name not in hints:
            raise TypeError(
                f"Tool {func.__name__!r}: parameter {param.name!r} needs an annotation."
            )
        default = ... if param.default is inspect.Parameter.empty else param.default
        fields[param.name] = (
            hints[param.name],
            Field(default=default, description=arg_docs.get(param.name)),
        )

    model_name = "".join(part.title() for part in func.__name__.split("_")) + "Input"
    input_model = create_model(
        model_name,
        __config__=ConfigDict(extra="forbid"),
        **fields,
    )
    return Tool(name=name or func.__name__, description=summary, input_model=input_model, func=func)


@overload
def tool(func: Callable[..., Any], /) -> Tool: ...
@overload
def tool(*, name: str | None = None) -> Callable[[Callable[..., Any]], Tool]: ...


def tool(
    func: Callable[..., Any] | None = None, /, *, name: str | None = None
) -> Tool | Callable[[Callable[..., Any]], Tool]:
    """Turn a typed, documented function into a :class:`Tool`.

    Usable bare (``@tool``) or with options (``@tool(name="search")``).

    Raises:
        ValueError: The function has no docstring.
        TypeError: A parameter has no type annotation.
    """
    if func is not None:
        return _build_tool(func, name)
    return lambda f: _build_tool(f, name)


DEFAULT_MAX_OUTPUT_CHARS = 20_000
_HEAD_SHARE = 0.7


def truncate_output(text: str, limit: int) -> str:
    """Keep the start and end of ``text`` within ``limit`` characters.

    The end is kept as well as the start because that is where test failures and
    error messages usually are.
    """
    if len(text) <= limit:
        return text
    head = int(limit * _HEAD_SHARE)
    tail = limit - head
    omitted = len(text) - head - tail
    return f"{text[:head]}\n\n[... {omitted:,} characters truncated ...]\n\n{text[-tail:]}"


def _format_result(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, default=str)


def _format_validation_error(exc: ValidationError) -> str:
    problems = "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or '(root)'}: {err['msg']}" for err in exc.errors()
    )
    return f"Invalid arguments: {problems}"


class ToolRegistry:
    """Holds tools by name and executes tool calls.

    Execution never raises for tool-level problems: unknown tools, bad arguments and
    exceptions inside a tool all become error results the model can read and react to.
    """

    def __init__(
        self, tools: Iterable[Tool] = (), *, max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS
    ) -> None:
        """Create a registry.

        Args:
            tools: Tools to register.
            max_output_chars: Longer tool results are truncated (start and end kept).
        """
        self._tools: dict[str, Tool] = {}
        self.max_output_chars = max_output_chars
        for t in tools:
            self.register(t)

    def register(self, t: Tool) -> None:
        """Add a tool.

        Raises:
            ValueError: A tool with the same name is already registered.
        """
        if t.name in self._tools:
            raise ValueError(f"Tool {t.name!r} is already registered.")
        self._tools[t.name] = t

    def get(self, name: str) -> Tool | None:
        """Look up a tool by name."""
        return self._tools.get(name)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)

    def specs(self) -> list[ToolSpec]:
        """Tool specs sorted by name, so requests are byte-stable (helps prompt caching)."""
        return [self._tools[n].spec for n in sorted(self._tools)]

    async def execute(self, call: ToolCall) -> ToolResult:
        """Run one tool call and return its result (never raises for tool errors)."""

        def error(message: str) -> ToolResult:
            content = truncate_output(message, self.max_output_chars)
            return ToolResult(tool_call_id=call.id, content=content, is_error=True)

        if call.parse_error:
            return error(f"Could not run {call.name!r}: {call.parse_error}")
        t = self._tools.get(call.name)
        if t is None:
            available = ", ".join(sorted(self._tools)) or "(none)"
            return error(f"Unknown tool {call.name!r}. Available tools: {available}")
        if t.input_model is None:
            try:
                value = await t.func(dict(call.arguments))
            except ToolError as exc:
                return error(str(exc))
            except Exception as exc:  # any tool failure is reported to the model, never raised
                return error(f"{type(exc).__name__}: {exc}")
            return ToolResult(
                tool_call_id=call.id,
                content=truncate_output(_format_result(value), self.max_output_chars),
            )
        try:
            validated = t.input_model.model_validate(call.arguments)
        except ValidationError as exc:
            return error(_format_validation_error(exc))

        kwargs = {name: getattr(validated, name) for name in type(validated).model_fields}
        try:
            if inspect.iscoroutinefunction(t.func):
                value = await t.func(**kwargs)
            else:
                value = await asyncio.to_thread(t.func, **kwargs)
        except ToolError as exc:
            return error(str(exc))
        except Exception as exc:  # any tool failure is reported to the model, never raised
            return error(f"{type(exc).__name__}: {exc}")
        content = truncate_output(_format_result(value), self.max_output_chars)
        return ToolResult(tool_call_id=call.id, content=content)
