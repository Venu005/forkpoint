"""Tools from MCP servers.

Servers are configured in the usual ``mcpServers`` JSON format::

    {"mcpServers": {
        "fetch":  {"command": "uvx", "args": ["mcp-server-fetch"]},
        "docs":   {"url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ..."}}
    }}

Each server tool becomes ``<server>__<tool>`` (only ``[a-zA-Z0-9_-]``, at most 64
characters, as LLM APIs require). MCP tools go through the same policy gate, recorder and
replay as built-in tools. Servers run on the host, outside the sandbox, with a minimal
environment plus whatever ``env`` their config sets: only add servers you trust.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
from typing import TYPE_CHECKING, Any, Self

import httpx2
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, PaginatedRequestParams
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from forkpoint.errors import ConfigError, ForkpointError, ToolError
from forkpoint.sandbox.shell import minimal_env
from forkpoint.tools.registry import Tool, raw_tool

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from types import TracebackType

    from mcp.types import Tool as MCPToolInfo

_UNSAFE = re.compile(r"[^a-zA-Z0-9_-]+")
MAX_TOOL_NAME = 64


class MCPConnectionError(ForkpointError):
    """An MCP server could not be started or reached."""


class MCPServerConfig(BaseModel):
    """One server: either a ``command`` (stdio) or a ``url`` (streamable HTTP)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    cwd: str | None = None
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=120.0, gt=0)

    @model_validator(mode="after")
    def _one_transport(self) -> Self:
        if (self.command is None) == (self.url is None):
            raise ValueError("set exactly one of 'command' (stdio) or 'url' (HTTP)")
        return self


class _ConfigFile(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    servers: dict[str, MCPServerConfig] = Field(default_factory=dict, alias="mcpServers")


def load_mcp_config(path: Path) -> dict[str, MCPServerConfig]:
    """Read an ``mcpServers`` JSON file.

    Raises:
        ConfigError: The file is missing, not JSON, or has invalid entries.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read MCP config {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path} is not valid JSON: {exc}") from exc
    try:
        return _ConfigFile.model_validate(data).servers
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise ConfigError(f"{path} is not a valid MCP config: {problems}") from exc


def tool_name(server: str, tool: str) -> str:
    """``server__tool`` with characters LLM APIs reject replaced, at most 64 chars."""

    def clean(part: str) -> str:
        return _UNSAFE.sub("_", part).strip("_") or "x"

    return f"{clean(server)}__{clean(tool)}"[:MAX_TOOL_NAME]


def render_result(result: CallToolResult) -> str:
    """Turn an MCP tool result into text for the model."""
    parts: list[str] = []
    for item in result.content:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            parts.append(text)
        else:
            mime = getattr(item, "mime_type", None) or getattr(item, "mimeType", None)
            parts.append(f"[{item.type} content omitted{f' ({mime})' if mime else ''}]")
    if not parts and result.structured_content is not None:
        parts.append(json.dumps(result.structured_content, sort_keys=True, default=str))
    return "\n".join(parts)


class MCPToolset:
    """Connects to MCP servers and exposes their tools; use as an async context manager."""

    def __init__(
        self, servers: Mapping[str, MCPServerConfig], *, log_dir: Path | None = None
    ) -> None:
        """Prepare connections to ``servers``; server stderr goes to ``log_dir`` if given."""
        self.servers = dict(servers)
        self.log_dir = log_dir
        self.tools: list[Tool] = []
        self._stack = contextlib.AsyncExitStack()

    async def __aenter__(self) -> Self:
        """Start or connect to every server and list its tools."""
        try:
            for name, config in self.servers.items():
                session = await self._connect(name, config)
                for info in await self._list_tools(name, session):
                    self.tools.append(self._make_tool(name, config, session, info))
        except BaseException:
            await self._stack.aclose()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close every session and stop stdio servers."""
        await self._stack.aclose()

    async def _connect(self, name: str, config: MCPServerConfig) -> ClientSession:
        try:
            if config.command is not None:
                params = StdioServerParameters(
                    command=config.command,
                    args=config.args,
                    env={**minimal_env(), **config.env},
                    cwd=config.cwd,
                )
                errlog = self._errlog(name)
                read, write = await self._stack.enter_async_context(
                    stdio_client(params, errlog=errlog)
                )
            else:
                assert config.url is not None  # noqa: S101 - guaranteed by the config validator
                client = await self._stack.enter_async_context(
                    httpx2.AsyncClient(headers=config.headers, timeout=config.timeout_seconds)
                )
                read, write = await self._stack.enter_async_context(
                    streamable_http_client(config.url, http_client=client)
                )
            session = await self._stack.enter_async_context(ClientSession(read, write))
            await asyncio.wait_for(session.initialize(), config.timeout_seconds)
        except (OSError, TimeoutError, httpx2.HTTPError) as exc:
            raise MCPConnectionError(f"MCP server {name!r} failed to start: {exc}") from exc
        except Exception as exc:
            raise MCPConnectionError(f"MCP server {name!r} failed to start: {exc!r}") from exc
        return session

    def _errlog(self, name: str) -> Any:
        if self.log_dir is None:
            return self._stack.enter_context(open(os.devnull, "w"))  # noqa: PTH123
        self.log_dir.mkdir(parents=True, exist_ok=True)
        path = self.log_dir / f"mcp-{tool_name(name, 'log')}.log"
        return self._stack.enter_context(path.open("a", encoding="utf-8"))

    @staticmethod
    async def _list_tools(name: str, session: ClientSession) -> list[MCPToolInfo]:
        tools: list[MCPToolInfo] = []
        cursor: str | None = None
        while True:
            params = PaginatedRequestParams(cursor=cursor) if cursor else None
            page = await session.list_tools(params=params)
            tools.extend(page.tools)
            cursor = page.next_cursor
            if not cursor:
                return tools

    @staticmethod
    def _make_tool(
        server: str, config: MCPServerConfig, session: ClientSession, info: MCPToolInfo
    ) -> Tool:
        remote_name = info.name

        async def handler(arguments: dict[str, Any]) -> str:
            try:
                result = await asyncio.wait_for(
                    session.call_tool(remote_name, arguments), config.timeout_seconds
                )
            except TimeoutError as exc:
                raise ToolError(
                    f"MCP tool {remote_name} timed out after {config.timeout_seconds:g}s"
                ) from exc
            if not isinstance(result, CallToolResult):
                raise ToolError(
                    f"MCP tool {remote_name} asked for input, which Forkpoint can't give"
                )
            text = render_result(result)
            if result.is_error:
                raise ToolError(text or f"MCP tool {remote_name} failed")
            return text

        description = (info.description or info.title or remote_name).strip()
        return raw_tool(
            tool_name(server, remote_name),
            f"{description} (MCP server: {server})",
            dict(info.input_schema),
            handler,
        )
