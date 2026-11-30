"""The real `forkpoint mcp` process, driven by Forkpoint's own MCP client."""

import sys
from pathlib import Path

from forkpoint.models import ToolCall
from forkpoint.record.store import RunStore
from forkpoint.tools import ToolRegistry
from forkpoint.tools.mcp import MCPServerConfig, MCPToolset

from .test_server import record


async def test_forkpoint_mcp_over_stdio(tmp_path: Path) -> None:
    home = tmp_path / "home"
    run_id = await record(RunStore(home), "6 * 7", "42")
    servers = {
        "forkpoint": MCPServerConfig(
            command=sys.executable,
            args=["-m", "forkpoint", "mcp"],
            env={"FORKPOINT_HOME": str(home)},
        )
    }
    async with MCPToolset(servers) as toolset:
        registry = ToolRegistry(toolset.tools)
        names = [s.name for s in registry.specs()]
        assert "forkpoint__get_run" in names
        assert "forkpoint__run_eval" not in names  # read-only by default

        listed = await registry.execute(ToolCall(id="a", name="forkpoint__list_runs", arguments={}))
        assert run_id in listed.content
        shown = await registry.execute(
            ToolCall(id="b", name="forkpoint__get_run", arguments={"run": "last"})
        )
        assert "← 42" in shown.content
        missing = await registry.execute(
            ToolCall(id="c", name="forkpoint__get_run", arguments={"run": "nope"})
        )
        assert missing.is_error
        assert "No run matches 'nope'" in missing.content  # message survives the protocol
