import asyncio
import json
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from mcp.types import CallToolResult, ImageContent, TextContent

from forkpoint.errors import ConfigError
from forkpoint.loop import RunConfig
from forkpoint.models import ToolCall
from forkpoint.policy import GuardedTools, Policy
from forkpoint.providers.fake import FakeProvider, text_response, tool_response
from forkpoint.record.recorder import run_recorded
from forkpoint.record.redact import Redactor
from forkpoint.record.store import RunStore
from forkpoint.replay.replayer import replay_events
from forkpoint.tools import ToolRegistry
from forkpoint.tools.mcp import (
    MCPConnectionError,
    MCPServerConfig,
    MCPToolset,
    load_mcp_config,
    render_result,
    tool_name,
)

SERVER = str(Path(__file__).parents[1] / "fixtures" / "mcp_test_server.py")
STDIO = {"test": MCPServerConfig(command=sys.executable, args=[SERVER])}


def call(name: str, **arguments: object) -> ToolCall:
    return ToolCall(id="c", name=name, arguments=dict(arguments))


def test_load_config(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "local": {"command": "uvx", "args": ["mcp-server-fetch"], "env": {"X": "1"}},
                    "remote": {
                        "url": "https://example.com/mcp",
                        "headers": {"Authorization": "Bearer t"},
                    },
                }
            }
        )
    )
    servers = load_mcp_config(path)
    assert servers["local"].command == "uvx"
    assert servers["remote"].headers == {"Authorization": "Bearer t"}


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("{", "not valid JSON"),
        ('{"mcpServers": {"x": {}}}', "exactly one of"),
        ('{"mcpServers": {"x": {"command": "a", "url": "b"}}}', "exactly one of"),
        ('{"mcpServers": {"x": {"command": "a", "nope": 1}}}', "not a valid MCP config"),
    ],
)
def test_bad_configs(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "mcp.json"
    path.write_text(content)
    with pytest.raises(ConfigError, match=message):
        load_mcp_config(path)
    with pytest.raises(ConfigError, match="cannot read"):
        load_mcp_config(tmp_path / "missing.json")


def test_tool_names_are_safe_for_llm_apis() -> None:
    assert tool_name("docs", "search.docs") == "docs__search_docs"
    assert tool_name("my server!", "get/item") == "my_server__get_item"
    assert tool_name("...", "???") == "x__x"
    assert len(tool_name("s" * 50, "t" * 50)) == 64


def test_render_result() -> None:
    mixed = CallToolResult(
        content=[
            TextContent(type="text", text="hello"),
            ImageContent(type="image", data="AAAA", mime_type="image/png"),
        ]
    )
    assert render_result(mixed) == "hello\n[image content omitted (image/png)]"
    structured = CallToolResult(content=[], structured_content={"b": 1, "a": 2})
    assert render_result(structured) == '{"a": 2, "b": 1}'


async def test_stdio_server_tools_through_the_registry(tmp_path: Path) -> None:
    async with MCPToolset(STDIO, log_dir=tmp_path / "logs") as toolset:
        registry = ToolRegistry(toolset.tools)
        assert [s.name for s in registry.specs()] == [
            "test__add",
            "test__fail",
            "test__search_docs",
        ]
        add_spec = next(s for s in registry.specs() if s.name == "test__add")
        assert add_spec.description == "Add two integers. (MCP server: test)"
        assert add_spec.input_schema["required"] == ["a", "b"]
        assert (await registry.execute(call("test__add", a=2, b=3))).content == "5"
        assert (
            await registry.execute(call("test__search_docs", query="mcp"))
        ).content == "results for mcp"
        failed = await registry.execute(call("test__fail", message="boom"))
        assert failed.is_error
        assert "fail" in failed.content
        bad = await registry.execute(call("test__add", a="x"))
        assert bad.is_error
    assert (tmp_path / "logs").is_dir()  # server stderr kept out of the terminal


async def test_unknown_command_fails_clearly() -> None:
    servers = {"ghost": MCPServerConfig(command="definitely-not-a-real-command-xyz")}
    with pytest.raises(MCPConnectionError, match="'ghost' failed to start"):
        async with MCPToolset(servers):
            pass


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def http_server() -> Iterator[str]:
    port = _free_port()
    proc = subprocess.Popen(  # noqa: S603 - our own test server
        [sys.executable, SERVER, "http", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


async def test_http_server(http_server: str) -> None:
    servers = {"remote": MCPServerConfig(url=http_server, headers={"X-Test": "1"})}
    async with MCPToolset(servers) as toolset:
        registry = ToolRegistry(toolset.tools)
        assert (await registry.execute(call("remote__add", a=40, b=2))).content == "42"


async def test_mcp_run_is_policed_recorded_and_replays_without_the_server(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "home")
    policy = Policy.from_yaml("default: deny\ntools:\n  'test__*': allow\n  test__fail: deny\n")
    script = [
        tool_response(
            ToolCall(id="a", name="test__add", arguments={"a": 20, "b": 22}),
            ToolCall(id="b", name="test__fail", arguments={"message": "x"}),
        ),
        text_response("20 + 22 = 42"),
    ]
    async with MCPToolset(STDIO) as toolset:
        gate = GuardedTools(ToolRegistry(toolset.tools), policy)
        run_id, result = await run_recorded(
            "add",
            RunConfig(model="claude-opus-5-5"),
            FakeProvider(script),
            gate,
            store=store,
            redactor=Redactor(),
            gate=gate,
            policy=policy,
        )
    assert result.final_text == "20 + 22 = 42"
    outcomes = {r.call.name: r.outcome for r in gate.records}
    assert outcomes == {"test__add": "ran", "test__fail": "denied"}
    # the server is gone now; replay still works from the recording
    report = await replay_events(store.read_events(run_id))
    assert report.identical, report.mismatch
    await asyncio.sleep(0)
