"""The real `rewind mcp` process, driven by Rewind's own MCP client."""

import sys
from pathlib import Path

from rewind.models import ToolCall
from rewind.record.store import RunStore
from rewind.tools import ToolRegistry
from rewind.tools.mcp import MCPServerConfig, MCPToolset

from .test_server import record


async def test_rewind_mcp_over_stdio(tmp_path: Path) -> None:
    home = tmp_path / "home"
    run_id = await record(RunStore(home), "6 * 7", "42")
    servers = {
        "rewind": MCPServerConfig(
            command=sys.executable, args=["-m", "rewind", "mcp"], env={"REWIND_HOME": str(home)}
        )
    }
    async with MCPToolset(servers) as toolset:
        registry = ToolRegistry(toolset.tools)
        names = [s.name for s in registry.specs()]
        assert "rewind__get_run" in names
        assert "rewind__run_eval" not in names  # read-only by default

        listed = await registry.execute(ToolCall(id="a", name="rewind__list_runs", arguments={}))
        assert run_id in listed.content
        shown = await registry.execute(
            ToolCall(id="b", name="rewind__get_run", arguments={"run": "last"})
        )
        assert "← 42" in shown.content
        missing = await registry.execute(
            ToolCall(id="c", name="rewind__get_run", arguments={"run": "nope"})
        )
        assert missing.is_error
        assert "No run matches 'nope'" in missing.content  # message survives the protocol
