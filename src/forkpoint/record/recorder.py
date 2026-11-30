"""Turns a live run into an event log, without the agent loop knowing.

The recorder wraps the provider and the tool executor (decorator pattern) and listens to
the policy gate. Each event is redacted, then appended to the run's log immediately.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from forkpoint import __version__
from forkpoint.context.compaction import COMPACTION_CALL
from forkpoint.errors import ProviderError
from forkpoint.loop import LoopObserver, check_config, run_agent
from forkpoint.record.events import Event, EventType, content_hash
from forkpoint.replay.snapshot import SnapshotError, WorkspaceSnapshots, git_available

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from forkpoint.context.compaction import CompactionResult
    from forkpoint.loop import RunConfig, ToolExecutor
    from forkpoint.models import (
        GenerationConfig,
        Message,
        ProviderResponse,
        RunResult,
        ToolCall,
        ToolResult,
        ToolSpec,
    )
    from forkpoint.policy.gate import GateRecord, GuardedTools
    from forkpoint.policy.policy import Policy
    from forkpoint.providers.base import Provider
    from forkpoint.providers.pricing import ModelPrice
    from forkpoint.record.redact import Redactor
    from forkpoint.record.store import RunStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Fingerprint:
    """A request in its stored (redacted, JSON) form plus its hash."""

    request_hash: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    config: dict[str, Any]


def fingerprint_request(
    messages: Sequence[Message],
    tools: Sequence[ToolSpec],
    config: GenerationConfig,
    redactor: Redactor,
) -> Fingerprint:
    """The one definition of "the same request", shared by recording and replay."""
    redacted = redactor.redact([m.model_dump(mode="json") for m in messages])
    tool_specs = [t.model_dump(mode="json") for t in tools]
    generation = config.model_dump(mode="json")
    request_hash = content_hash({"messages": redacted, "tools": tool_specs, "config": generation})
    return Fingerprint(request_hash, redacted, tool_specs, generation)


def _elapsed_ms(start: float) -> int:
    return round((time.monotonic() - start) * 1000)


class Recorder:
    """Writes the events of one run to a :class:`RunStore`."""

    def __init__(
        self,
        store: RunStore,
        run_id: str,
        redactor: Redactor,
        snapshots: WorkspaceSnapshots | None = None,
    ) -> None:
        """Record into ``run_id`` (already created in ``store``).

        With ``snapshots``, the workspace is committed before every step and at the end.
        """
        self.store = store
        self.snapshots = snapshots
        self.run_id = run_id
        self.redactor = redactor
        self.step = 0
        self._seq = 0
        self._started = time.monotonic()
        self._last_request_seq: int | None = None
        self._last_response_seq: int | None = None
        self._call_seqs: dict[str, int] = {}
        self._sent_messages = 0
        self._sent_hash = content_hash([])
        self._tools_hash: str | None = None

    def emit(self, type_: EventType, payload: dict[str, Any], parent: int | None = None) -> int:
        """Redact ``payload``, append the event, and return its ``seq``."""
        self._seq += 1
        event = Event(
            run_id=self.run_id,
            seq=self._seq,
            step=self.step,
            type=type_,
            parent_seq=parent,
            payload=self.redactor.redact(payload),
        )
        self.store.append_event(event)
        return self._seq

    # -- lifecycle ---------------------------------------------------------------

    def start(
        self, *, task: str, config: RunConfig, policy: Policy | None, extra: Mapping[str, Any]
    ) -> None:
        """Write ``run.start`` with everything needed to understand or re-run the run."""
        self.emit(
            EventType.RUN_START,
            {
                "task": task,
                "config": config.model_dump(mode="json"),
                "policy": policy.model_dump(mode="json") if policy else None,
                "forkpoint_version": __version__,
                **extra,
            },
        )

    async def take_snapshot(self, message: str) -> str | None:
        """Snapshot the workspace; failures are logged and disable further snapshots."""
        if self.snapshots is None:
            return None
        try:
            return await self.snapshots.snapshot(message)
        except SnapshotError as exc:
            logger.warning("workspace snapshots disabled: %s", exc)
            self.snapshots = None
            return None

    def finish(self, result: RunResult, snapshot: str | None = None) -> None:
        """Write ``run.end`` and the final summary row."""
        duration = time.monotonic() - self._started
        self.emit(
            EventType.RUN_END,
            {
                "stop_reason": result.stop_reason.value,
                "final_text": result.final_text,
                "steps": result.steps,
                "usage": result.usage.model_dump(mode="json"),
                "cost_usd": result.cost_usd,
                "error": result.error,
                "duration_s": round(duration, 3),
                "workspace_snapshot": snapshot,
            },
        )
        self.store.finish_run(
            self.run_id,
            status=result.stop_reason.value,
            steps=result.steps,
            total_tokens=result.usage.total_tokens,
            cost_usd=result.cost_usd,
            duration_s=duration,
            error=self.redactor.redact_text(result.error) if result.error else None,
        )

    def crash(self, exc: BaseException) -> None:
        """Record an unexpected exception (a bug, Ctrl-C, ...) and mark the run crashed."""
        message = self.redactor.redact_text(f"{type(exc).__name__}: {exc}")
        self.emit(EventType.ERROR, {"message": message, "fatal": True})
        duration = time.monotonic() - self._started
        self.emit(EventType.RUN_END, {"stop_reason": "crashed", "error": message})
        self.store.finish_run(
            self.run_id,
            status="crashed",
            steps=self.step,
            total_tokens=0,
            cost_usd=None,
            duration_s=duration,
            error=message,
        )

    # -- provider side -----------------------------------------------------------

    def wrap_provider(self, provider: Provider) -> RecordingProvider:
        """A provider that records every request and response."""
        return RecordingProvider(provider, self)

    def before_request(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        config: GenerationConfig,
        snapshot: str | None = None,
    ) -> int:
        """Write ``llm.request``: new messages only, tools when they change, and a hash.

        If the history was replaced rather than extended (compaction), the full message list
        is stored with ``reset: true``.
        """
        self.step += 1
        fp = fingerprint_request(messages, tools, config, self.redactor)
        tools_hash = content_hash(fp.tools)
        appended = (
            self._sent_messages <= len(fp.messages)
            and content_hash(fp.messages[: self._sent_messages]) == self._sent_hash
        )
        payload: dict[str, Any] = {
            "request_hash": fp.request_hash,
            "message_count": len(messages),
            "new_messages": fp.messages[self._sent_messages :] if appended else fp.messages,
            "tools_hash": tools_hash,
            "config": fp.config,
            "workspace_snapshot": snapshot,
        }
        if not appended:
            payload["reset"] = True
        if tools_hash != self._tools_hash:
            payload["tools"] = fp.tools
            self._tools_hash = tools_hash
        self._sent_messages = len(messages)
        self._sent_hash = content_hash(fp.messages)
        self._last_request_seq = self.emit(EventType.LLM_REQUEST, payload)
        return self._last_request_seq

    def before_compaction_request(
        self, messages: Sequence[Message], config: GenerationConfig
    ) -> int:
        """Write the summary request of a compaction (not a loop step)."""
        fp = fingerprint_request(messages, [], config, self.redactor)
        return self.emit(
            EventType.LLM_REQUEST,
            {
                "purpose": "compaction",
                "request_hash": fp.request_hash,
                "messages": fp.messages,
                "config": fp.config,
            },
        )

    def on_compaction(self, step: int, result: CompactionResult) -> None:
        """Write ``context.compaction`` after older turns were replaced by a summary."""
        self.emit(
            EventType.CONTEXT_COMPACTION,
            {
                "before_step": step,
                "before_tokens": result.before_tokens,
                "after_tokens": result.after_tokens,
                "removed_messages": result.removed_messages,
                "kept_messages": result.kept_messages,
                "summary": result.summary,
            },
        )

    def after_response(
        self,
        response: ProviderResponse,
        request_seq: int,
        started: float,
        *,
        compaction: bool = False,
    ) -> None:
        """Write ``llm.response``."""
        payload: dict[str, Any] = {
            "response": response.model_dump(mode="json"),
            "duration_ms": _elapsed_ms(started),
        }
        if compaction:
            payload["purpose"] = "compaction"
            self.emit(EventType.LLM_RESPONSE, payload, parent=request_seq)
            return
        self._last_response_seq = self.emit(EventType.LLM_RESPONSE, payload, parent=request_seq)

    def on_provider_error(self, exc: ProviderError, request_seq: int) -> None:
        """Write an ``error`` event for a failed model call."""
        self.emit(
            EventType.ERROR,
            {
                "message": str(exc),
                "provider": exc.provider,
                "retryable": exc.retryable,
                "status_code": exc.status_code,
                "fatal": False,
            },
            parent=request_seq,
        )

    # -- tool side ---------------------------------------------------------------

    def wrap_tools(self, tools: ToolExecutor) -> RecordingTools:
        """A tool executor that records every call and result."""
        return RecordingTools(tools, self)

    def on_tool_call(self, call: ToolCall) -> int:
        """Write ``tool.call``, linked to the response that requested it."""
        seq = self.emit(
            EventType.TOOL_CALL,
            {"call": call.model_dump(mode="json")},
            parent=self._last_response_seq,
        )
        self._call_seqs[call.id] = seq
        return seq

    def on_tool_result(self, result: ToolResult, call_seq: int, started: float) -> None:
        """Write ``tool.result``, linked to its call."""
        self.emit(
            EventType.TOOL_RESULT,
            {"result": result.model_dump(mode="json"), "duration_ms": _elapsed_ms(started)},
            parent=call_seq,
        )

    def on_gate_record(self, record: GateRecord) -> None:
        """Write ``policy.decision`` (use as the gate's ``listener``)."""
        self.emit(
            EventType.POLICY_DECISION,
            {
                "tool_call_id": record.call.id,
                "tool": record.call.name,
                "action": record.decision.action,
                "reason": record.decision.reason,
                "outcome": record.outcome,
                "approval": record.approval,
            },
            parent=self._call_seqs.get(record.call.id),
        )


class RecordingProvider:
    """Provider wrapper that reports to a :class:`Recorder`."""

    def __init__(self, inner: Provider, recorder: Recorder) -> None:
        """Wrap ``inner``."""
        self.inner = inner
        self.recorder = recorder
        self.name = inner.name

    async def complete(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        config: GenerationConfig,
    ) -> ProviderResponse:
        """Record the request, call the real provider, record the outcome."""
        compaction = COMPACTION_CALL.get()
        if compaction:
            request_seq = self.recorder.before_compaction_request(messages, config)
        else:
            snapshot = await self.recorder.take_snapshot(f"before step {self.recorder.step + 1}")
            request_seq = self.recorder.before_request(messages, tools, config, snapshot)
        started = time.monotonic()
        try:
            response = await self.inner.complete(messages, tools, config)
        except ProviderError as exc:
            self.recorder.on_provider_error(exc, request_seq)
            raise
        self.recorder.after_response(response, request_seq, started, compaction=compaction)
        return response


class RecordingTools:
    """Tool executor wrapper that reports to a :class:`Recorder`."""

    def __init__(self, inner: ToolExecutor, recorder: Recorder) -> None:
        """Wrap ``inner``."""
        self.inner = inner
        self.recorder = recorder

    def specs(self) -> list[ToolSpec]:
        """The wrapped executor's specs."""
        return self.inner.specs()

    async def execute(self, call: ToolCall) -> ToolResult:
        """Record the call, run it, record the result."""
        call_seq = self.recorder.on_tool_call(call)
        started = time.monotonic()
        result = await self.inner.execute(call)
        self.recorder.on_tool_result(result, call_seq, started)
        return result


class _RecordingObserver(LoopObserver):
    """Passes loop events to the recorder, then to the caller's observer."""

    def __init__(self, recorder: Recorder, inner: LoopObserver | None) -> None:
        self.recorder = recorder
        self.inner = inner or LoopObserver()

    def on_response(self, step: int, response: ProviderResponse) -> None:
        self.inner.on_response(step, response)

    def on_tool_result(self, step: int, call: ToolCall, result: ToolResult) -> None:
        self.inner.on_tool_result(step, call, result)

    def on_compaction(self, step: int, result: CompactionResult) -> None:
        self.recorder.on_compaction(step, result)
        self.inner.on_compaction(step, result)


async def run_recorded(
    task: str,
    config: RunConfig,
    provider: Provider,
    tools: ToolExecutor,
    *,
    store: RunStore,
    redactor: Redactor,
    gate: GuardedTools | None = None,
    policy: Policy | None = None,
    pricing: Mapping[str, ModelPrice] | None = None,
    observer: LoopObserver | None = None,
    compaction_decider: Callable[[int, int, int], bool] | None = None,
    repo: str | None = None,
    sandbox: str | None = None,
    workspace: str | None = None,
    snapshot_root: Path | None = None,
    parent_run_id: str | None = None,
    fork_step: int | None = None,
) -> tuple[str, RunResult]:
    """Run the agent and record it. Returns ``(run_id, result)``.

    With ``snapshot_root`` (a sandbox copy), the files are snapshotted before every step
    so the run can be forked later. An unexpected exception marks the run ``crashed``
    and is re-raised.
    """
    check_config(config, pricing)
    run = store.create_run(
        task=task,
        model=config.model,
        repo=repo,
        sandbox=sandbox,
        workspace=workspace,
        parent_run_id=parent_run_id,
        fork_step=fork_step,
    )
    snapshots = None
    if snapshot_root is not None and git_available():
        snapshots = WorkspaceSnapshots(snapshot_root, store.snapshot_dir(run.id))
        try:
            await snapshots.init()
        except SnapshotError as exc:
            logger.warning("workspace snapshots disabled: %s", exc)
            snapshots = None
    recorder = Recorder(store, run.id, redactor, snapshots)
    recorder.start(
        task=task,
        config=config,
        policy=policy,
        extra={
            "repo": repo,
            "sandbox": sandbox,
            "workspace": workspace,
            "snapshots": snapshots is not None,
            "parent_run_id": parent_run_id,
            "fork_step": fork_step,
        },
    )
    if gate is not None:
        gate.listener = recorder.on_gate_record
    try:
        result = await run_agent(
            task,
            config,
            recorder.wrap_provider(provider),
            recorder.wrap_tools(tools),
            pricing=pricing,
            observer=_RecordingObserver(recorder, observer),
            compaction_decider=compaction_decider,
        )
    except BaseException as exc:
        recorder.crash(exc)
        raise
    recorder.finish(result, await recorder.take_snapshot("end of run"))
    return run.id, result
