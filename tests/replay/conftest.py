"""Helpers to record runs with scripted providers for replay tests."""

import asyncio
from collections.abc import Sequence
from pathlib import Path

import pytest

from forkpoint.loop import RunConfig
from forkpoint.models import ProviderResponse, ToolCall
from forkpoint.policy import GuardedTools, Policy
from forkpoint.providers.fake import FakeProvider, text_response, tool_response
from forkpoint.record.events import Event
from forkpoint.record.recorder import run_recorded
from forkpoint.record.redact import Redactor
from forkpoint.record.store import RunStore
from forkpoint.tools import ToolRegistry, tool

POLICY = Policy.from_yaml("default: allow\ntools:\n  forbidden: deny\n")


@tool
def double(x: int) -> int:
    """Double a number."""
    return x * 2


@tool
def forbidden() -> str:
    """Never allowed."""
    return "nope"


def tools() -> GuardedTools:
    return GuardedTools(ToolRegistry([double, forbidden]), POLICY)


class Recorder:
    def __init__(self, store: RunStore) -> None:
        self.store = store

    async def record(
        self,
        script: Sequence[ProviderResponse | Exception],
        config: RunConfig | None = None,
        provider: FakeProvider | None = None,
    ) -> list[Event]:
        guarded = tools()
        try:
            run_id, _ = await run_recorded(
                "double some numbers",
                config or RunConfig(model="claude-opus-5-5", max_steps=6),
                provider or FakeProvider(script),
                guarded,
                store=self.store,
                redactor=Redactor(),
                gate=guarded,
                policy=POLICY,
            )
        except RuntimeError:
            run_id = self.store.list_runs()[0].id
        return self.store.read_events(run_id)


@pytest.fixture
def store(tmp_path: Path) -> RunStore:
    return RunStore(tmp_path / "home")


@pytest.fixture
def recorder(store: RunStore) -> Recorder:
    return Recorder(store)


def standard_script() -> list[ProviderResponse | Exception]:
    return [
        tool_response(
            ToolCall(id="a", name="double", arguments={"x": 2}),
            ToolCall(id="b", name="forbidden"),
        ),
        tool_response(ToolCall(id="c", name="double", arguments={"x": 4})),
        text_response("2 doubled is 4, then 8"),
    ]


class SlowProvider(FakeProvider):
    async def complete(self, messages, tools, config):  # type: ignore[no-untyped-def]
        if len(self.requests) >= 1:
            await asyncio.sleep(5)
        return await super().complete(messages, tools, config)
