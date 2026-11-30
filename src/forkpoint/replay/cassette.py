"""Recorded runs as cassettes: responses and tool results the real loop can be fed again.

A :class:`CassetteProvider` answers the loop's requests from the recording and checks
that each request matches what was recorded (by fingerprint). A mismatch means the code
now builds a different conversation than it did when the run was recorded.
"""

from __future__ import annotations

import difflib
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from forkpoint.context.compaction import COMPACTION_CALL
from forkpoint.errors import ForkpointError, ProviderError
from forkpoint.loop import RunConfig
from forkpoint.models import ProviderResponse, ToolResult, ToolSpec
from forkpoint.record.events import EventType
from forkpoint.record.recorder import Fingerprint, fingerprint_request
from forkpoint.record.redact import Redactor

if TYPE_CHECKING:
    from collections.abc import Sequence

    from forkpoint.loop import ToolExecutor
    from forkpoint.models import GenerationConfig, Message, ToolCall
    from forkpoint.providers.base import Provider
    from forkpoint.record.events import Event

_DIFF_LINES = 40


class ReplayMismatchError(ForkpointError):
    """The replayed run asked for something the recording doesn't contain."""

    def __init__(self, step: int, detail: str) -> None:
        super().__init__(f"step {step}: {detail}")
        self.step = step
        self.detail = detail


class RecordingEndedError(ForkpointError):
    """The loop asked for a step the recording doesn't have (it was cut short)."""

    def __init__(self, step: int) -> None:
        super().__init__(f"the recording has no response for step {step}")
        self.step = step


@dataclass
class CassetteStep:
    """Everything recorded for one loop step."""

    step: int
    request_hash: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    config: dict[str, Any]
    snapshot: str | None = None
    response: ProviderResponse | None = None
    error: dict[str, Any] | None = None
    tool_results: dict[str, ToolResult] = field(default_factory=dict)


@dataclass
class CompactionCall:
    """A recorded summary request made by compaction."""

    request_hash: str
    response: ProviderResponse | None = None
    error: dict[str, Any] | None = None


@dataclass
class Cassette:
    """A run rebuilt from its events."""

    run_id: str
    task: str
    config: RunConfig
    start: dict[str, Any]
    steps: list[CassetteStep]
    end: dict[str, Any] | None
    compactions: list[CompactionCall] = field(default_factory=list)
    compaction_steps: set[int] = field(default_factory=set)  # steps preceded by compaction

    @property
    def recorded_stop(self) -> str | None:
        """How the recorded run ended (``None`` if it has no ``run.end``)."""
        return str(self.end["stop_reason"]) if self.end else None

    @property
    def final_snapshot(self) -> str | None:
        """Workspace snapshot taken when the run ended."""
        return self.end.get("workspace_snapshot") if self.end else None

    @classmethod
    def from_events(cls, events: Sequence[Event]) -> Cassette:
        """Rebuild a cassette from a run's events.

        Raises:
            ValueError: The events don't start with ``run.start``.
        """
        if not events or events[0].type is not EventType.RUN_START:
            raise ValueError("not a Forkpoint run log: the first event must be run.start")
        start = events[0].payload
        steps: list[CassetteStep] = []
        by_request: dict[int, CassetteStep] = {}
        compactions: dict[int, CompactionCall] = {}
        compaction_steps: set[int] = set()
        messages: list[dict[str, Any]] = []
        tools: list[dict[str, Any]] = []
        end: dict[str, Any] | None = None
        for event in events[1:]:
            payload = event.payload
            if event.type is EventType.LLM_REQUEST and payload.get("purpose") == "compaction":
                compactions[event.seq] = CompactionCall(request_hash=payload["request_hash"])
            elif event.type is EventType.LLM_REQUEST:
                new = list(payload["new_messages"])
                messages = new if payload.get("reset") else messages + new
                tools = payload.get("tools", tools)
                step = CassetteStep(
                    step=event.step,
                    request_hash=payload["request_hash"],
                    messages=messages,
                    tools=tools,
                    config=payload["config"],
                    snapshot=payload.get("workspace_snapshot"),
                )
                steps.append(step)
                by_request[event.seq] = step
            elif event.type is EventType.LLM_RESPONSE and event.parent_seq in compactions:
                compactions[event.parent_seq].response = ProviderResponse.model_validate(
                    payload["response"]
                )
            elif event.type is EventType.ERROR and event.parent_seq in compactions:
                compactions[event.parent_seq].error = payload
            elif event.type is EventType.CONTEXT_COMPACTION:
                compaction_steps.add(int(payload["before_step"]))
            elif event.type is EventType.LLM_RESPONSE and event.parent_seq in by_request:
                by_request[event.parent_seq].response = ProviderResponse.model_validate(
                    payload["response"]
                )
            elif event.type is EventType.ERROR and event.parent_seq in by_request:
                by_request[event.parent_seq].error = payload
            elif event.type is EventType.TOOL_RESULT and steps:
                result = ToolResult.model_validate(payload["result"])
                steps[-1].tool_results[result.tool_call_id] = result
            elif event.type is EventType.RUN_END:
                end = payload
        return cls(
            run_id=events[0].run_id,
            task=str(start["task"]),
            config=RunConfig.model_validate(start["config"]),
            start=start,
            steps=steps,
            end=end,
            compactions=[compactions[seq] for seq in sorted(compactions)],
            compaction_steps=compaction_steps,
        )


def _first_message_difference(expected: list[dict[str, Any]], actual: list[dict[str, Any]]) -> str:
    for index, (want, got) in enumerate(zip(expected, actual, strict=False)):
        if want != got:
            diff = difflib.unified_diff(
                json.dumps(want, indent=2, sort_keys=True).splitlines(),
                json.dumps(got, indent=2, sort_keys=True).splitlines(),
                fromfile="recorded",
                tofile="replayed",
                lineterm="",
            )
            lines = list(diff)[:_DIFF_LINES]
            return f"message {index} differs:\n" + "\n".join(lines)
    return f"recorded {len(expected)} messages, replay built {len(actual)}"


def explain_mismatch(step: CassetteStep, actual: Fingerprint) -> str:
    """Say what differs between the recorded and the replayed request."""
    if actual.config != step.config:
        keys = sorted(
            k for k in {*step.config, *actual.config} if step.config.get(k) != actual.config.get(k)
        )
        return "generation config differs in: " + ", ".join(keys)
    if actual.tools != step.tools:
        recorded = [t["name"] for t in step.tools]
        replayed = [t["name"] for t in actual.tools]
        return f"tool specs differ (recorded {recorded}, replayed {replayed})"
    return _first_message_difference(step.messages, actual.messages)


class CassetteProvider:
    """Answers from a cassette; optionally hands over to a live provider from a step on."""

    name = "replay"

    def __init__(
        self,
        cassette: Cassette,
        *,
        strict: bool = True,
        verify: bool = True,
        live: Provider | None = None,
        live_from: int | None = None,
    ) -> None:
        """Replay ``cassette``.

        Args:
            cassette: The recording.
            strict: Raise on request drift (otherwise collect warnings).
            verify: Check request fingerprints at all (fork turns this off).
            live: Provider used from ``live_from`` on (fork).
            live_from: First step answered live.
        """
        self.cassette = cassette
        self.strict = strict
        self.verify = verify
        self.live = live
        self.live_from = live_from
        self.step = 0
        self.current: CassetteStep | None = None
        self.warnings: list[str] = []
        self._redactor = Redactor()  # recordings are already redacted; patterns are idempotent
        self._next_compaction = 0

    def is_live(self, step: int) -> bool:
        """Whether ``step`` is answered by the live provider."""
        return self.live is not None and self.live_from is not None and step >= self.live_from

    async def complete(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        config: GenerationConfig,
    ) -> ProviderResponse:
        """Return the recorded response for the next step (or ask the live provider)."""
        if COMPACTION_CALL.get():
            return await self._compaction_response(messages, config)
        self.step += 1
        if self.is_live(self.step):
            assert self.live is not None  # noqa: S101 - narrowed by is_live
            self.current = None
            return await self.live.complete(messages, tools, config)
        if self.step > len(self.cassette.steps):
            raise RecordingEndedError(self.step)
        recorded = self.cassette.steps[self.step - 1]
        self.current = recorded
        if self.verify:
            actual = fingerprint_request(messages, tools, config, self._redactor)
            if actual.request_hash != recorded.request_hash:
                detail = explain_mismatch(recorded, actual)
                if self.strict:
                    raise ReplayMismatchError(self.step, detail)
                self.warnings.append(f"step {self.step}: {detail}")
        if recorded.error is not None:
            raise ProviderError(
                str(recorded.error.get("message", "recorded provider error")),
                provider=str(recorded.error.get("provider", "replay")),
                retryable=bool(recorded.error.get("retryable", False)),
                status_code=recorded.error.get("status_code"),
            )
        if recorded.response is None:
            raise RecordingEndedError(self.step)
        return recorded.response

    def decide_compaction(self, step: int, estimated: int, threshold: int) -> bool:
        """Repeat the recorded compaction decisions; decide normally once live."""
        if self.is_live(step):
            return estimated >= threshold
        return step in self.cassette.compaction_steps

    async def _compaction_response(
        self, messages: Sequence[Message], config: GenerationConfig
    ) -> ProviderResponse:
        upcoming = self.step + 1
        if self.is_live(upcoming):
            assert self.live is not None  # noqa: S101 - narrowed by is_live
            return await self.live.complete(messages, [], config)
        if self._next_compaction >= len(self.cassette.compactions):
            raise ReplayMismatchError(upcoming, "a compaction happened that isn't in the recording")
        recorded = self.cassette.compactions[self._next_compaction]
        self._next_compaction += 1
        if self.verify:
            actual = fingerprint_request(messages, [], config, self._redactor)
            if actual.request_hash != recorded.request_hash:
                detail = "the compaction summary request differs from the recording"
                if self.strict:
                    raise ReplayMismatchError(upcoming, detail)
                self.warnings.append(f"step {upcoming}: {detail}")
        if recorded.error is not None:
            raise ProviderError(
                str(recorded.error.get("message", "recorded provider error")),
                provider=str(recorded.error.get("provider", "replay")),
                retryable=bool(recorded.error.get("retryable", False)),
                status_code=recorded.error.get("status_code"),
            )
        if recorded.response is None:
            raise RecordingEndedError(upcoming)
        return recorded.response


class CassetteTools:
    """Returns recorded tool results; optionally runs live tools once the provider is live."""

    def __init__(self, provider: CassetteProvider, live: ToolExecutor | None = None) -> None:
        """Serve tool results for whatever step ``provider`` is on."""
        self.provider = provider
        self.live = live

    def specs(self) -> list[ToolSpec]:
        """Tools for the upcoming step: recorded ones, or the live ones after a fork point."""
        upcoming = self.provider.step + 1
        if self.live is not None and self.provider.is_live(upcoming):
            return self.live.specs()
        steps = self.provider.cassette.steps
        recorded = steps[min(upcoming, len(steps)) - 1].tools if steps else []
        return [ToolSpec.model_validate(spec) for spec in recorded]

    async def execute(self, call: ToolCall) -> ToolResult:
        """The recorded result for ``call`` (or a live run after the fork point)."""
        if self.live is not None and self.provider.is_live(self.provider.step):
            return await self.live.execute(call)
        current = self.provider.current
        result = current.tool_results.get(call.id) if current else None
        if result is None:
            raise ReplayMismatchError(
                self.provider.step, f"tool call {call.name} ({call.id}) is not in the recording"
            )
        return result
