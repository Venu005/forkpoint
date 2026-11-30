"""Record the replay fixtures in tests/fixtures/runs/.

Every fixture is a real run recorded through the real recorder. CI replays them strictly
(tests/replay/test_fixtures.py), so a change to how the loop builds conversations fails
the build on purpose. Re-record only when such a change is intended:

    uv run python scripts/record_fixtures.py            # scripted model (no API key)
    uv run python scripts/record_fixtures.py --live     # also record with real Claude

Local paths are replaced with placeholders before writing, and the script refuses to
write a file that still contains your home directory.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from forkpoint.config import load_settings
from forkpoint.errors import ProviderError
from forkpoint.loop import RunConfig
from forkpoint.models import ProviderResponse, ToolCall, Usage
from forkpoint.policy import GuardedTools, Policy
from forkpoint.prompts import load_prompt
from forkpoint.providers import create_provider, parse_model
from forkpoint.providers.base import Provider
from forkpoint.providers.fake import FakeProvider, text_response, tool_response
from forkpoint.record.events import Event, EventType
from forkpoint.record.recorder import run_recorded
from forkpoint.record.redact import Redactor
from forkpoint.record.store import RunStore
from forkpoint.sandbox.shell import LocalShell
from forkpoint.sandbox.workspace import prepare_workspace
from forkpoint.tools import ToolRegistry
from forkpoint.tools.demo import DEMO_TOOLS
from forkpoint.tools.workspace import workspace_tools

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "runs"
DEMO_REPO = ROOT / "examples" / "demo-repo"
USAGE = Usage(input_tokens=1_000, output_tokens=200)
# No plugin autoload: keeps output free of machine-specific warnings and paths.
TEST_COMMAND = "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q -p no:cacheprovider"

Scenario = Callable[[RunStore, Provider | None], Awaitable[str]]


def _call(id_: str, name: str, **arguments: object) -> ToolCall:
    return ToolCall(id=id_, name=name, arguments=dict(arguments))


async def calculator(store: RunStore, live: Provider | None) -> str:
    provider = live or FakeProvider(
        [
            tool_response(_call("c1", "calculator", expression="1234 * 5678"), usage=USAGE),
            text_response("1234 * 5678 = 7006652", usage=USAGE),
        ]
    )
    gate = GuardedTools(ToolRegistry(DEMO_TOOLS), Policy.builtin())
    run_id, _ = await run_recorded(
        "Use the calculator tool to compute 1234 * 5678, then reply with the number.",
        RunConfig(model="claude-opus-5-5", max_steps=6, effort="low"),
        provider, gate, store=store, redactor=Redactor(), gate=gate, policy=gate.policy,
    )  # fmt: skip
    return run_id


async def demo_repo_fix(store: RunStore, live: Provider | None) -> str:
    workspace = prepare_workspace(DEMO_REPO, "workdir", store.home / "sandboxes")
    provider = live or FakeProvider(
        [
            tool_response(_call("r1", "read_file", path="paginate.py"), usage=USAGE),
            tool_response(
                _call("e1", "edit_file", path="paginate.py",
                      old_text="start = page * per_page", new_text="start = (page - 1) * per_page"),
                usage=USAGE,
            ),
            tool_response(_call("t1", "run_shell", command=TEST_COMMAND), usage=USAGE),
            text_response("Fixed the off-by-one in paginate(); all 5 tests pass.", usage=USAGE),
        ]
    )  # fmt: skip
    registry = ToolRegistry(workspace_tools(workspace, LocalShell(workspace.root)))
    gate = GuardedTools(registry, Policy.builtin())
    run_id, _ = await run_recorded(
        "The tests fail. Find and fix the bug.",
        RunConfig(model="claude-opus-5-5", max_steps=12, system=load_prompt("coding_v1")),
        provider, gate, store=store, redactor=Redactor(), gate=gate, policy=gate.policy,
        repo=str(DEMO_REPO), sandbox="workdir", workspace=str(workspace.root),
    )  # fmt: skip
    return run_id


async def parallel_with_denial(store: RunStore, live: Provider | None) -> str:
    del live  # scripted only: needs exact tool calls
    policy = Policy.from_yaml("default: allow\ntools:\n  current_time: deny\n")
    provider = FakeProvider(
        [
            tool_response(
                _call("p1", "calculator", expression="2 + 2"),
                _call("p2", "current_time"),
                _call("p3", "calculator", expression="10 / 4"),
                usage=USAGE,
            ),
            text_response("2 + 2 = 4 and 10 / 4 = 2.5; the clock tool was blocked.", usage=USAGE),
        ]
    )
    gate = GuardedTools(ToolRegistry(DEMO_TOOLS), policy)
    run_id, _ = await run_recorded(
        "Compute 2+2 and 10/4 and tell me the time.",
        RunConfig(model="claude-opus-5-5"),
        provider, gate, store=store, redactor=Redactor(), gate=gate, policy=policy,
    )  # fmt: skip
    return run_id


async def provider_error(store: RunStore, live: Provider | None) -> str:
    del live
    responses: list[ProviderResponse | Exception] = [
        tool_response(_call("x1", "calculator", expression="3 * 3"), usage=USAGE),
        ProviderError("Anthropic API error 529: Overloaded", provider="anthropic",
                      retryable=True, status_code=529),
    ]  # fmt: skip
    gate = GuardedTools(ToolRegistry(DEMO_TOOLS), Policy.builtin())
    run_id, _ = await run_recorded(
        "What is 3 * 3?", RunConfig(model="claude-opus-5-5"), FakeProvider(responses), gate,
        store=store, redactor=Redactor(), gate=gate, policy=gate.policy,
    )  # fmt: skip
    return run_id


async def cost_budget(store: RunStore, live: Provider | None) -> str:
    del live
    big = Usage(input_tokens=200_000, output_tokens=10_000)  # $1.00 per step on Opus 5.5
    provider = FakeProvider(
        [tool_response(_call(f"b{i}", "calculator", expression=f"{i} + 1"), usage=big)
         for i in range(10)]
    )  # fmt: skip
    gate = GuardedTools(ToolRegistry(DEMO_TOOLS), Policy.builtin())
    run_id, _ = await run_recorded(
        "Keep counting.", RunConfig(model="claude-opus-5-5", max_cost_usd=2.5), provider, gate,
        store=store, redactor=Redactor(), gate=gate, policy=gate.policy,
    )  # fmt: skip
    return run_id


async def compaction(store: RunStore, live: Provider | None) -> str:
    del live
    big = Usage(input_tokens=600, output_tokens=50)
    small = Usage(input_tokens=40, output_tokens=20)
    script: list[ProviderResponse | Exception] = []
    for step in range(1, 6):
        if step >= 3:  # keep 1 turn: compaction possible once 2 assistant turns exist
            summary = f"Computed {step - 2} sums so far; continue counting."
            script.append(text_response(summary, usage=small))
        if step <= 4:
            call = _call(f"k{step}", "calculator", expression=f"{step} + {step}")
            script.append(tool_response(call, usage=big))
        else:
            script.append(text_response("Done: 2, 4, 6, 8.", usage=big))
    gate = GuardedTools(ToolRegistry(DEMO_TOOLS), Policy.builtin())
    config = RunConfig(model="claude-opus-5-5", compact_at_tokens=500, compact_keep_turns=1)
    run_id, _ = await run_recorded(
        "Double the numbers 1 to 4 with the calculator.", config, FakeProvider(script), gate,
        store=store, redactor=Redactor(), gate=gate, policy=gate.policy,
    )  # fmt: skip
    return run_id


SCRIPTED: dict[str, Scenario] = {
    "compaction": compaction,
    "calculator": calculator,
    "demo-repo-fix": demo_repo_fix,
    "parallel-with-denial": parallel_with_denial,
    "provider-error": provider_error,
    "cost-budget": cost_budget,
}
LIVE: dict[str, Scenario] = {"calculator": calculator, "demo-repo-fix": demo_repo_fix}


def _sanitise(events: list[Event], replacements: dict[str, str]) -> str:
    """Replace local paths in run.start (not part of any request hash) and check the rest."""
    lines = []
    for event in events:
        clean = event
        if event.type is EventType.RUN_START:
            payload = dict(event.payload)
            for key in ("repo", "workspace"):
                if payload.get(key):
                    payload[key] = f"<{key}>"
            clean = event.model_copy(update={"payload": payload})
        lines.append(clean.to_json())
    text = "\n".join(lines) + "\n"
    for needle, label in replacements.items():
        if needle and needle in text:
            raise SystemExit(f"refusing to write a fixture containing {label} ({needle})")
    return text


async def main(live: bool) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="forkpoint-fixtures-"))
    os.environ["FORKPOINT_HOME"] = str(home)
    store = RunStore(home)
    jobs: list[tuple[str, Scenario, Provider | None]] = [
        (name, fn, None) for name, fn in SCRIPTED.items()
    ]
    if live:
        settings = load_settings()
        provider = create_provider(parse_model("claude-opus-5-5"), settings)
        jobs += [(f"live-{name}", fn, provider) for name, fn in LIVE.items()]
    try:
        for name, scenario, provider in jobs:
            run_id = await scenario(store, provider)
            text = _sanitise(
                store.read_events(run_id),
                {str(Path.home()): "your home directory", str(home): "the temp directory"},
            )
            (OUT / f"{name}.jsonl").write_text(text, encoding="utf-8")
            sys.stdout.write(f"wrote {name}.jsonl ({len(text.splitlines())} events)\n")
    finally:
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true", help="also record with real Claude")
    asyncio.run(main(parser.parse_args().live))
