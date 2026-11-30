import json
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ResourceError, ToolError

from forkpoint.loop import RunConfig
from forkpoint.mcp_server.server import build_server
from forkpoint.models import ToolCall
from forkpoint.policy import GuardedTools, Policy
from forkpoint.providers.fake import FakeProvider, text_response, tool_response
from forkpoint.record.recorder import run_recorded
from forkpoint.record.redact import Redactor
from forkpoint.record.store import RunStore
from forkpoint.tools import ToolRegistry
from forkpoint.tools.demo import DEMO_TOOLS


async def record(store: RunStore, expression: str, answer: str) -> str:
    gate = GuardedTools(ToolRegistry(DEMO_TOOLS), Policy.builtin())
    script = [
        tool_response(ToolCall(id="c", name="calculator", arguments={"expression": expression})),
        text_response(answer),
    ]
    run_id, _ = await run_recorded(
        f"compute {expression}",
        RunConfig(model="claude-opus-5-5"),
        FakeProvider(script),
        gate,
        store=store,
        redactor=Redactor(),
        gate=gate,
    )
    return run_id


@pytest.fixture
async def store_with_runs(tmp_path: Path) -> tuple[RunStore, str, str]:
    store = RunStore(tmp_path / "home")
    a = await record(store, "1234 * 5678", "7006652")
    b = await record(store, "2 + 2", "4")
    return store, a, b


def text(result) -> str:  # type: ignore[no-untyped-def]
    return "".join(getattr(c, "text", "") for c in result.content)


async def test_read_only_tools(store_with_runs: tuple[RunStore, str, str]) -> None:
    store, a, b = store_with_runs
    server = build_server(store)
    assert [t.name for t in await server.list_tools()] == [
        "list_runs",
        "get_run",
        "get_step",
        "diff_runs",
        "search_events",
        "replay_run",
    ]
    listed = text(await server.call_tool("list_runs", {}))
    assert a in listed
    assert b in listed
    assert "completed" in listed

    run = text(await server.call_tool("get_run", {"run": a[-6:]}))
    assert f"Run {a}" in run
    assert "→ calculator" in run
    assert "← 7006652" in run

    step = text(await server.call_tool("get_step", {"run": "last", "step": 1}))
    assert "request: 1 messages" in step

    diff = text(await server.call_tool("diff_runs", {"run_a": a, "run_b": b}))
    assert "first differ at step 1" in diff

    replay = text(await server.call_tool("replay_run", {"run": a}))
    assert replay.startswith("identical: identical: 2 steps, 0 model calls")


async def test_search_events(store_with_runs: tuple[RunStore, str, str]) -> None:
    store, a, _ = store_with_runs
    server = build_server(store)
    found = text(await server.call_tool("search_events", {"query": "7006652"}))
    assert a in found
    assert "tool.result" in found
    only_results = text(
        await server.call_tool("search_events", {"query": "7006652", "event_type": "llm.response"})
    )
    assert "tool.result" not in only_results
    capped = text(await server.call_tool("search_events", {"query": "calculator", "limit": 1}))
    assert "[stopped at 1 matches]" in capped
    assert "No events mention" in text(
        await server.call_tool("search_events", {"query": "zzz-nothing"})
    )
    with pytest.raises(ToolError, match="must not be empty"):
        await server.call_tool("search_events", {"query": "  "})


async def test_unknown_runs_are_clear_tool_errors(
    store_with_runs: tuple[RunStore, str, str],
) -> None:
    store, _, _ = store_with_runs
    server = build_server(store)
    with pytest.raises(ToolError, match="No run matches 'nope'"):
        await server.call_tool("get_run", {"run": "nope"})
    with pytest.raises(ToolError, match="matches 2 runs"):
        await server.call_tool("get_run", {"run": "20"})


async def test_run_eval_only_with_allow_run(store_with_runs: tuple[RunStore, str, str]) -> None:
    store, _, _ = store_with_runs
    calls: list[tuple[object, ...]] = []

    async def runner(bench, models, task, tag, trials):  # type: ignore[no-untyped-def]
        calls.append((bench, models, task, tag, trials))
        if bench == "broken":
            raise ValueError("no eval tasks found")
        return "## Forkpoint eval: bench"

    assert "run_eval" not in [
        t.name for t in await build_server(store, eval_runner=runner).list_tools()
    ]
    server = build_server(store, allow_run=True, eval_runner=runner)
    assert "run_eval" in [t.name for t in await server.list_tools()]
    report = text(
        await server.call_tool("run_eval", {"bench": "bench", "tag": "smoke", "trials": 99})
    )
    assert report == "## Forkpoint eval: bench"
    assert calls[0] == ("bench", None, None, "smoke", 5)  # trials capped
    with pytest.raises(ToolError, match="no eval tasks found"):
        await server.call_tool("run_eval", {"bench": "broken"})


async def test_resources(store_with_runs: tuple[RunStore, str, str]) -> None:
    store, a, _ = store_with_runs
    server = build_server(store)

    async def read(uri: str) -> str:
        return "".join(str(c.content) for c in await server.read_resource(uri))  # type: ignore[union-attr]

    runs = json.loads(await read("forkpoint://runs"))
    assert {r["id"] for r in runs} >= {a}
    assert json.loads(await read(f"forkpoint://runs/{a}"))["status"] == "completed"
    lines = (await read(f"forkpoint://runs/{a}/events")).splitlines()
    assert json.loads(lines[0])["type"] == "run.start"
    with pytest.raises(ResourceError, match="No run matches"):
        await read("forkpoint://runs/nope")
    with pytest.raises(ResourceError, match="No run matches"):
        await read("forkpoint://runs/nope/events")
