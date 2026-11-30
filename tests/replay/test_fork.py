from pathlib import Path

import pytest

from forkpoint.loop import RunConfig
from forkpoint.models import ToolCall
from forkpoint.policy import GuardedTools, Policy
from forkpoint.providers.fake import FakeProvider, text_response, tool_response
from forkpoint.record.events import EventType
from forkpoint.record.recorder import run_recorded
from forkpoint.record.redact import Redactor
from forkpoint.record.store import RunStore
from forkpoint.replay.cassette import Cassette
from forkpoint.replay.fork import (
    ForkError,
    ForkOverrides,
    plan_fork,
    resolve_source,
    restore_workspace,
    run_fork,
)
from forkpoint.replay.replayer import replay_events
from forkpoint.sandbox.shell import LocalShell
from forkpoint.sandbox.workspace import Workspace, prepare_workspace
from forkpoint.tools import ToolRegistry
from forkpoint.tools.workspace import workspace_tools

POLICY = Policy.from_yaml("default: allow\n")


def gate_for(ws: Workspace) -> GuardedTools:
    return GuardedTools(ToolRegistry(workspace_tools(ws, LocalShell(ws.root))), POLICY)


def write(id_: str, path: str, content: str) -> ToolCall:
    return ToolCall(id=id_, name="write_file", arguments={"path": path, "content": content})


@pytest.fixture
def store(tmp_path: Path) -> RunStore:
    return RunStore(tmp_path / "home")


async def record_original(store: RunStore, tmp_path: Path) -> str:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "notes.txt").write_text("v0\n")
    ws = prepare_workspace(repo, "workdir", store.home / "sandboxes")
    script = [
        tool_response(write("w1", "notes.txt", "v1\n")),  # step 1
        tool_response(write("w2", "notes.txt", "v2\n")),  # step 2
        tool_response(write("w3", "extra.txt", "x\n")),  # step 3
        text_response("wrote v2 and extra"),  # step 4
    ]
    gate = gate_for(ws)
    run_id, _ = await run_recorded(
        "edit notes",
        RunConfig(model="claude-opus-5-5"),
        FakeProvider(script),
        gate,
        store=store,
        redactor=Redactor(),
        gate=gate,
        policy=POLICY,
        repo=str(repo),
        sandbox="workdir",
        workspace=str(ws.root),
        snapshot_root=ws.root,
    )
    return run_id


async def test_fork_restores_files_replays_prefix_and_goes_live(
    store: RunStore, tmp_path: Path
) -> None:
    parent_id = await record_original(store, tmp_path)
    cassette = resolve_source(store, parent_id, 3)
    plan = plan_fork(cassette, 3, ForkOverrides(model="openai:gpt-test", max_steps=10))
    assert plan.config.model == "openai:gpt-test"
    assert plan.policy == POLICY

    ws = await restore_workspace(store, plan, store.home / "sandboxes")
    assert ws is not None
    # files as they were *before* step 3: v2 written, extra.txt not yet
    assert (ws.root / "notes.txt").read_text() == "v2\n"
    assert not (ws.root / "extra.txt").exists()

    live = FakeProvider(
        [tool_response(write("L1", "notes.txt", "fork\n")), text_response("forked")]
    )
    fork_id, result = await run_fork(
        plan, store=store, provider=live, tools=gate_for(ws), redactor=Redactor(), workspace=ws
    )
    assert result.final_text == "forked"
    assert result.steps == 4  # 2 replayed + 2 live
    assert len(live.requests) == 2  # only the live steps called the model
    assert live.requests[0].config.model == "gpt-test"
    # live request saw the full replayed history (task, 2 tool rounds)
    assert len(live.requests[0].messages) == 5
    assert (ws.root / "notes.txt").read_text() == "fork\n"

    summary = store.get_run(fork_id)
    assert summary.parent_run_id == parent_id
    assert summary.fork_step == 3
    start = store.read_events(fork_id)[0].payload
    assert start["parent_run_id"] == parent_id
    assert start["config"]["model"] == "openai:gpt-test"

    # the fork's own log replays identically too
    report = await replay_events(store.read_events(fork_id))
    assert report.identical, report.mismatch


async def test_fork_of_fork_before_its_fork_point_uses_the_parent(
    store: RunStore, tmp_path: Path
) -> None:
    parent_id = await record_original(store, tmp_path)
    plan = plan_fork(resolve_source(store, parent_id, 3), 3, ForkOverrides())
    ws = await restore_workspace(store, plan, store.home / "sandboxes")
    assert ws is not None
    fork_id, _ = await run_fork(
        plan,
        store=store,
        provider=FakeProvider([text_response("done")]),
        tools=gate_for(ws),
        redactor=Redactor(),
        workspace=ws,
    )
    assert resolve_source(store, fork_id, 2).run_id == parent_id
    assert resolve_source(store, fork_id, 3).run_id == fork_id


@pytest.mark.parametrize("at", [0, 5])
async def test_fork_step_out_of_range(store: RunStore, tmp_path: Path, at: int) -> None:
    parent_id = await record_original(store, tmp_path)
    with pytest.raises(ForkError, match=r"steps 1\.\.4"):
        plan_fork(Cassette.from_events(store.read_events(parent_id)), at, ForkOverrides())


async def test_fork_refuses_unrestorable_runs(store: RunStore, tmp_path: Path) -> None:
    parent_id = await record_original(store, tmp_path)
    events = store.read_events(parent_id)

    def with_start(**changes: object) -> Cassette:
        start = events[0].model_copy(update={"payload": {**events[0].payload, **changes}})
        return Cassette.from_events([start, *events[1:]])

    dest = store.home / "sandboxes"
    for cassette, message in [
        (with_start(sandbox="none"), "sandbox none"),
        (with_start(snapshots=False), "no workspace snapshots"),
        (with_start(workspace=str(tmp_path / "deleted")), "no longer exists"),
    ]:
        with pytest.raises(ForkError, match=message):
            await restore_workspace(store, plan_fork(cassette, 2, ForkOverrides()), dest)
    no_ws = with_start(workspace=None)
    assert await restore_workspace(store, plan_fork(no_ws, 2, ForkOverrides()), dest) is None


async def test_prefix_steps_have_no_policy_decisions(store: RunStore, tmp_path: Path) -> None:
    parent_id = await record_original(store, tmp_path)
    plan = plan_fork(resolve_source(store, parent_id, 4), 4, ForkOverrides())
    ws = await restore_workspace(store, plan, store.home / "sandboxes")
    assert ws is not None
    fork_id, _ = await run_fork(
        plan,
        store=store,
        provider=FakeProvider([text_response("same end")]),
        tools=gate_for(ws),
        redactor=Redactor(),
        workspace=ws,
    )
    events = store.read_events(fork_id)
    assert not [e for e in events if e.type is EventType.POLICY_DECISION]
    assert len([e for e in events if e.type is EventType.TOOL_RESULT]) == 3
