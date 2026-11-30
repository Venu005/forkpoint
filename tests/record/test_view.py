from datetime import UTC, datetime

from rich.console import Console

from forkpoint.record.events import Event, EventType
from forkpoint.record.store import RunSummary
from forkpoint.record.view import render_run, runs_table


def summary(**overrides: object) -> RunSummary:
    base: dict[str, object] = {
        "id": "20261130-000000-abcdef",
        "created_at": datetime(2026, 11, 30, tzinfo=UTC),
        "task": "do the thing",
        "model": "claude-opus-5-5",
        "status": "crashed",
        "duration_s": 125.0,
        "workspace": "/tmp/ws",
        "sandbox": "docker",
    }
    base.update(overrides)
    return RunSummary.model_validate(base)


def ev(seq: int, step: int, type_: EventType, payload: dict[str, object]) -> Event:
    return Event(run_id="r", seq=seq, step=step, type=type_, payload=payload)


def render(run: RunSummary, events: list[Event], step: int | None = None) -> str:
    console = Console(width=200, record=True, color_system=None)
    render_run(console, run, events, step=step)
    return console.export_text()


def test_interrupted_run_with_approval_and_error() -> None:
    long_text = "word " * 200
    events = [
        ev(1, 0, EventType.RUN_START, {"task": "x"}),
        ev(2, 1, EventType.LLM_REQUEST, {"message_count": 1, "request_hash": "f" * 64}),
        ev(
            3,
            1,
            EventType.LLM_RESPONSE,
            {
                "duration_ms": 900,
                "response": {
                    "message": {"content": [{"type": "text", "text": long_text}]},
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "finish_reason": "tool_use",
                },
            },
        ),
        ev(
            4,
            1,
            EventType.TOOL_CALL,
            {"call": {"id": "c", "name": "run_shell", "arguments": {"command": "make"}}},
        ),
        ev(
            5,
            1,
            EventType.POLICY_DECISION,
            {
                "tool_call_id": "c",
                "tool": "run_shell",
                "action": "ask",
                "reason": "needs approval",
                "outcome": "ran",
                "approval": "yes",
            },
        ),
        ev(
            6,
            1,
            EventType.TOOL_RESULT,
            {
                "result": {"tool_call_id": "c", "content": "built", "is_error": False},
                "duration_ms": 12,
            },
        ),
        ev(7, 2, EventType.ERROR, {"message": "overloaded"}),
    ]
    text = render(summary(), events)
    assert "workspace: /tmp/ws (docker)" in text
    assert "time: 2.1m" in text
    assert "policy ask → ran, approval: yes" in text
    assert "error: overloaded" in text
    assert "still going or was interrupted" in text
    assert "…" in text  # long reply truncated in the overview
    full = render(summary(), events, step=1)
    assert "request: 1 messages, hash ffffffffffff" in full
    assert "…" not in full  # untruncated in single-step mode
    assert "Step 2" not in full


def test_finished_run_with_error_and_runs_table() -> None:
    events = [
        ev(1, 0, EventType.RUN_START, {}),
        ev(
            2,
            1,
            EventType.RUN_END,
            {"stop_reason": "max_cost", "error": "spent $1.20", "final_text": ""},
        ),
    ]
    text = render(summary(status="max_cost", duration_s=None, workspace=None), events)
    assert "Finished: max_cost" in text
    assert "spent $1.20" in text
    assert "time: -" in text

    console = Console(width=200, record=True, color_system=None)
    console.print(runs_table([summary(status="weird", cost_usd=None)]))
    table = console.export_text()
    assert "20261130-000000-abcdef" in table
    assert "weird" in table
