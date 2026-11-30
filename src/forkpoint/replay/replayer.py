"""Replaying a recorded run through the real agent loop, with zero model calls."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from forkpoint.loop import run_agent
from forkpoint.replay.cassette import (
    Cassette,
    CassetteProvider,
    CassetteTools,
    RecordingEndedError,
    ReplayMismatchError,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from forkpoint.record.events import Event

# Stops that can end a recording mid-step; replay then simply runs out of recording.
_CUT_SHORT = {"max_time", "crashed", None}


@dataclass
class ReplayReport:
    """The outcome of a replay."""

    run_id: str
    identical: bool
    steps_replayed: int
    recorded_stop: str | None
    replayed_stop: str | None
    summary: str
    mismatch: str | None = None
    warnings: list[str] = field(default_factory=list)


async def replay_events(events: Sequence[Event], *, strict: bool = True) -> ReplayReport:
    """Replay a run from its events and report whether it behaves exactly the same."""
    cassette = Cassette.from_events(events)
    # Wall-clock limits can't be reproduced; a run cut short by one just ends early.
    config = cassette.config.model_copy(update={"max_wall_seconds": None})
    provider = CassetteProvider(cassette, strict=strict)
    tools = CassetteTools(provider)
    recorded_stop = cassette.recorded_stop
    recorded_steps = len(cassette.steps)

    def report(
        identical: bool, summary: str, replayed_stop: str | None, **extra: str
    ) -> ReplayReport:
        return ReplayReport(
            run_id=cassette.run_id,
            identical=identical,
            steps_replayed=provider.step,
            recorded_stop=recorded_stop,
            replayed_stop=replayed_stop,
            summary=summary,
            warnings=provider.warnings,
            mismatch=extra.get("mismatch"),
        )

    try:
        result = await run_agent(
            cassette.task, config, provider, tools, compaction_decider=provider.decide_compaction
        )
    except ReplayMismatchError as exc:
        return report(False, f"diverged at step {exc.step}", None, mismatch=exc.detail)
    except RecordingEndedError as exc:
        if recorded_stop in _CUT_SHORT and exc.step >= recorded_steps:
            reason = recorded_stop or "interrupted"
            return report(
                True,
                f"matches the recording up to where it ends (step {recorded_steps}, {reason})",
                recorded_stop,
            )
        return report(
            False,
            f"replay needed step {exc.step}, but the run stopped after step {recorded_steps} "
            f"({recorded_stop})",
            None,
            mismatch=str(exc),
        )

    replayed_stop = result.stop_reason.value
    recorded_text = (cassette.end or {}).get("final_text", result.final_text)
    problems = []
    if replayed_stop != recorded_stop:
        problems.append(f"stop reason {replayed_stop} vs recorded {recorded_stop}")
    if result.steps != recorded_steps:
        problems.append(f"{result.steps} steps vs recorded {recorded_steps}")
    if result.final_text != recorded_text:
        problems.append("final text differs")
    if problems:
        return report(
            False,
            "outcome differs: " + "; ".join(problems),
            replayed_stop,
            mismatch="; ".join(problems),
        )
    drift = f", {len(provider.warnings)} request(s) drifted" if provider.warnings else ""
    steps = f"{result.steps} step{'s' if result.steps != 1 else ''}"
    return report(True, f"identical: {steps}, 0 model calls{drift}", replayed_stop)
