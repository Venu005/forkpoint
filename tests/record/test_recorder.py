from pathlib import Path

import pytest

from forkpoint.errors import ProviderError
from forkpoint.loop import RunConfig
from forkpoint.models import ToolCall
from forkpoint.policy import GuardedTools, Policy
from forkpoint.providers.fake import FakeProvider, text_response, tool_response
from forkpoint.record.events import EventType
from forkpoint.record.recorder import Recorder, run_recorded
from forkpoint.record.redact import REDACTED, Redactor
from forkpoint.record.store import RunStore
from forkpoint.replay.snapshot import SnapshotError, WorkspaceSnapshots
from forkpoint.tools import ToolRegistry, tool

SECRET = "sk-ant-api03-supersecretvalue123"
POLICY = Policy.from_yaml("default: allow\ntools:\n  wipe: deny\n")
CONFIG = RunConfig(model="claude-opus-5-5", max_steps=5)


@tool
def read_env() -> str:
    """Return a file containing a secret."""
    return f"ANTHROPIC_API_KEY={SECRET}"


@tool
def echo(text: str) -> str:
    """Echo text."""
    return text


@tool
def wipe() -> str:
    """Dangerous."""
    return "wiped"


@pytest.fixture
def store(tmp_path: Path) -> RunStore:
    return RunStore(tmp_path / "home")


def gate() -> GuardedTools:
    return GuardedTools(ToolRegistry([read_env, echo, wipe]), POLICY)


async def record(store: RunStore, provider: FakeProvider, tools: GuardedTools | None = None):  # type: ignore[no-untyped-def]
    guarded = tools or gate()
    return await run_recorded(
        "do things",
        CONFIG,
        provider,
        guarded,
        store=store,
        redactor=Redactor(),
        gate=guarded,
        policy=POLICY,
        repo="/repo",
        sandbox="workdir",
    )


async def test_full_run_event_log(store: RunStore) -> None:
    provider = FakeProvider(
        [
            tool_response(
                ToolCall(id="a", name="read_env"),
                ToolCall(id="b", name="wipe"),
            ),
            text_response("all done"),
        ]
    )
    run_id, result = await record(store, provider)
    events = store.read_events(run_id)
    types = [e.type for e in events]
    assert types[:3] == [EventType.RUN_START, EventType.LLM_REQUEST, EventType.LLM_RESPONSE]
    assert types[-3:] == [EventType.LLM_REQUEST, EventType.LLM_RESPONSE, EventType.RUN_END]
    # parallel calls: each call is logged, then decided, then its result (finish order may vary)
    for call_id in ("a", "b"):
        call_seq = next(e.seq for e in events if e.payload.get("call", {}).get("id") == call_id)
        decision_seq = next(e.seq for e in events if e.payload.get("tool_call_id") == call_id)
        result_seq = next(
            e.seq for e in events if e.payload.get("result", {}).get("tool_call_id") == call_id
        )
        assert call_seq < decision_seq < result_seq
    assert [e.seq for e in events] == list(range(1, 13))
    assert [e.step for e in events] == [0, 1, 1, 1, 1, 1, 1, 1, 1, 2, 2, 2]
    by_seq = {e.seq: e for e in events}

    start = events[0].payload
    assert start["task"] == "do things"
    assert start["config"]["model"] == "claude-opus-5-5"
    assert start["policy"]["tools"] == {"wipe": "deny"}
    assert start["sandbox"] == "workdir"

    # parent links
    response = events[2]
    assert response.parent_seq == events[1].seq
    calls = [e for e in events if e.type is EventType.TOOL_CALL]
    assert all(c.parent_seq == response.seq for c in calls)
    for result_event in (e for e in events if e.type is EventType.TOOL_RESULT):
        call_event = by_seq[result_event.parent_seq]  # type: ignore[index]
        assert call_event.payload["call"]["id"] == result_event.payload["result"]["tool_call_id"]
    decisions = {e.payload["tool"]: e for e in events if e.type is EventType.POLICY_DECISION}
    assert decisions["wipe"].payload["outcome"] == "denied"
    assert by_seq[decisions["wipe"].parent_seq].payload["call"]["name"] == "wipe"  # type: ignore[index]

    # secrets never reach disk
    raw = store.events_path(run_id).read_text()
    assert SECRET not in raw
    assert REDACTED in raw

    # requests: first has the task + tools; second only the new messages, no tools
    first, second = (e.payload for e in events if e.type is EventType.LLM_REQUEST)
    assert first["message_count"] == 1
    assert [t["name"] for t in first["tools"]] == ["echo", "read_env", "wipe"]
    assert second["message_count"] == 3
    assert len(second["new_messages"]) == 2  # assistant tool calls + tool results
    assert "tools" not in second
    assert first["request_hash"] != second["request_hash"]

    summary = store.get_run(run_id)
    assert summary.status == "completed"
    assert summary.steps == 2
    assert result.final_text == "all done"
    assert events[-1].payload["stop_reason"] == "completed"


async def test_request_hash_is_stable_for_identical_runs(store: RunStore) -> None:
    def script() -> FakeProvider:
        return FakeProvider(
            [
                tool_response(ToolCall(id="a", name="echo", arguments={"text": "hi"})),
                text_response("ok"),
            ]
        )

    first_id, _ = await record(store, script())
    second_id, _ = await record(store, script())

    def hashes(run_id: str) -> list[str]:
        return [
            e.payload["request_hash"]
            for e in store.read_events(run_id)
            if e.type is EventType.LLM_REQUEST
        ]

    assert hashes(first_id) == hashes(second_id)


async def test_provider_error_is_recorded(store: RunStore) -> None:
    provider = FakeProvider(
        [ProviderError("overloaded", provider="fake", retryable=True, status_code=529)]
    )
    run_id, _ = await record(store, provider)
    events = store.read_events(run_id)
    error = next(e for e in events if e.type is EventType.ERROR)
    assert error.payload == {
        "message": "overloaded",
        "provider": "fake",
        "retryable": True,
        "status_code": 529,
        "fatal": False,
    }
    assert error.parent_seq == events[1].seq
    assert store.get_run(run_id).status == "error"
    assert store.get_run(run_id).error == "overloaded"


async def test_unexpected_exception_marks_run_crashed(store: RunStore) -> None:
    provider = FakeProvider([RuntimeError(f"bug leaking {SECRET}")])
    with pytest.raises(RuntimeError):
        await record(store, provider)
    run = store.list_runs()[0]
    assert run.status == "crashed"
    assert run.error is not None
    assert SECRET not in run.error
    events = store.read_events(run.id)
    assert events[-1].type is EventType.RUN_END
    assert events[-1].payload["stop_reason"] == "crashed"
    assert events[-2].payload["fatal"] is True


async def test_snapshots_taken_before_each_step_and_at_end(store: RunStore, tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "f.txt").write_text("one")

    @tool
    def change() -> str:
        """Modify the workspace."""
        (ws / "f.txt").write_text("two")
        return "changed"

    guarded = GuardedTools(ToolRegistry([change]), POLICY)
    provider = FakeProvider([tool_response(ToolCall(id="a", name="change")), text_response("ok")])
    run_id, _ = await run_recorded(
        "change it",
        CONFIG,
        provider,
        guarded,
        store=store,
        redactor=Redactor(),
        gate=guarded,
        snapshot_root=ws,
    )
    events = store.read_events(run_id)
    snaps = [e.payload["workspace_snapshot"] for e in events if e.type is EventType.LLM_REQUEST]
    end_snap = events[-1].payload["workspace_snapshot"]
    assert all(snaps)
    assert end_snap
    assert events[0].payload["snapshots"] is True
    assert store.snapshot_dir(run_id).is_dir()
    diff = await WorkspaceSnapshots(ws, store.snapshot_dir(run_id)).diff(snaps[0], snaps[1])
    assert "-one" in diff
    assert "+two" in diff


async def test_snapshot_failure_does_not_break_the_run(store: RunStore, tmp_path: Path) -> None:
    class Broken:
        async def snapshot(self, message: str) -> str:
            raise SnapshotError("disk full")

    recorder = Recorder(store, store.create_run(task="t", model="m").id, Redactor(), Broken())  # type: ignore[arg-type]
    assert await recorder.take_snapshot("x") is None
    assert recorder.snapshots is None
