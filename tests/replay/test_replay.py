import json

import pytest

from forkpoint.errors import ProviderError
from forkpoint.loop import RunConfig
from forkpoint.record.events import Event, EventType
from forkpoint.replay.cassette import Cassette
from forkpoint.replay.replayer import replay_events

from .conftest import Recorder, SlowProvider, standard_script


def tamper(events: list[Event], seq: int, **payload_updates: object) -> list[Event]:
    out = []
    for event in events:
        updated = event
        if event.seq == seq:
            updated = event.model_copy(update={"payload": {**event.payload, **payload_updates}})
        out.append(updated)
    return out


async def test_recorded_run_replays_identically(recorder: Recorder) -> None:
    events = await recorder.record(standard_script())
    report = await replay_events(events)
    assert report.identical, report.mismatch
    assert report.steps_replayed == 3
    assert report.recorded_stop == report.replayed_stop == "completed"
    assert report.summary == "identical: 3 steps, 0 model calls"


async def test_cassette_rebuilds_steps(recorder: Recorder) -> None:
    cassette = Cassette.from_events(await recorder.record(standard_script()))
    assert cassette.task == "double some numbers"
    assert [s.step for s in cassette.steps] == [1, 2, 3]
    assert set(cassette.steps[0].tool_results) == {"a", "b"}
    assert cassette.steps[0].tool_results["b"].is_error  # denied by policy, replayed as-is
    assert len(cassette.steps[2].messages) == 5
    assert cassette.recorded_stop == "completed"


async def test_provider_error_replays_identically(recorder: Recorder) -> None:
    events = await recorder.record(
        [standard_script()[0], ProviderError("overloaded", provider="fake", retryable=True)]
    )
    report = await replay_events(events)
    assert report.identical
    assert report.replayed_stop == "error"


async def test_run_cut_short_by_time_limit(recorder: Recorder) -> None:
    config = RunConfig(model="claude-opus-5-5", max_steps=6, max_wall_seconds=0.2)
    events = await recorder.record([], config, provider=SlowProvider(standard_script()))
    assert events[-1].payload["stop_reason"] == "max_time"
    report = await replay_events(events)
    assert report.identical, report.summary
    assert "up to where it ends" in report.summary


async def test_crashed_run_replays_up_to_the_crash(recorder: Recorder) -> None:
    events = await recorder.record([standard_script()[0], RuntimeError("bug")])
    assert events[-1].payload["stop_reason"] == "crashed"
    report = await replay_events(events)
    assert report.identical, report.summary


async def test_changed_conversation_is_caught_with_a_readable_diff(recorder: Recorder) -> None:
    events = await recorder.record(standard_script())
    # Simulate a code change: the loop would now send a different task message.
    tampered = tamper(events, 1, task="double some OTHER numbers")
    report = await replay_events(tampered)
    assert not report.identical
    assert report.summary == "diverged at step 1"
    assert report.mismatch is not None
    assert "message 0 differs" in report.mismatch
    assert "OTHER" in report.mismatch


async def test_changed_config_is_named(recorder: Recorder) -> None:
    events = await recorder.record(standard_script())
    config = {**events[0].payload["config"], "max_tokens": 999}
    report = await replay_events(tamper(events, 1, config=config))
    assert report.mismatch == "generation config differs in: max_tokens"


async def test_lenient_mode_collects_drift_and_continues(recorder: Recorder) -> None:
    events = await recorder.record(standard_script())
    report = await replay_events(tamper(events, 1, task="changed"), strict=False)
    assert report.identical
    assert len(report.warnings) == 3
    assert "3 request(s) drifted" in report.summary


async def test_unknown_tool_call_id_is_a_mismatch(recorder: Recorder) -> None:
    events = await recorder.record(standard_script())
    response = next(e for e in events if e.type is EventType.LLM_RESPONSE)
    payload = json.loads(json.dumps(response.payload))
    payload["response"]["message"]["content"][0]["id"] = "zzz"
    report = await replay_events(tamper(events, response.seq, **payload))
    assert not report.identical
    assert "not in the recording" in (report.mismatch or "")


async def test_replay_wanting_more_steps_than_recorded(recorder: Recorder) -> None:
    events = await recorder.record(standard_script())
    # Drop the last step's request/response but keep run.end "completed"
    last_request = [e for e in events if e.type is EventType.LLM_REQUEST][-1].seq
    trimmed = [e for e in events if e.seq < last_request or e.type is EventType.RUN_END]
    report = await replay_events(trimmed)
    assert not report.identical
    assert "replay needed step 3" in report.summary


async def test_outcome_difference_detected(recorder: Recorder) -> None:
    events = await recorder.record(standard_script())
    end = events[-1]
    report = await replay_events(tamper(events, end.seq, stop_reason="max_steps", final_text="x"))
    assert not report.identical
    assert "stop reason completed vs recorded max_steps" in report.summary
    assert "final text differs" in report.summary


def test_not_a_run_log() -> None:
    with pytest.raises(ValueError, match="not a Forkpoint run log"):
        Cassette.from_events([])
