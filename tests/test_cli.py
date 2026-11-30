import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from forkpoint import __version__, cli
from forkpoint.cli import app
from forkpoint.errors import ProviderError
from forkpoint.models import ToolCall, Usage
from forkpoint.providers.fake import FakeProvider, text_response, tool_response
from tests.evals.test_runner import bad, good, make_bench

runner = CliRunner()

V1_COMMANDS = ["run", "runs", "show", "replay", "fork", "diff", "eval", "export", "mcp", "ui"]


def test_help_lists_all_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in V1_COMMANDS:
        assert name in result.output


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"forkpoint {__version__}"


def test_bad_config_is_one_line_error(forkpoint_home: Path) -> None:
    forkpoint_home.mkdir(parents=True)
    (forkpoint_home / "config.toml").write_text("default_model = \n")
    result = runner.invoke(app, ["runs"])
    assert result.exit_code == 2
    assert "config error" in result.output.lower()
    assert "Traceback" not in result.output


def use_fake(monkeypatch: pytest.MonkeyPatch, provider: FakeProvider) -> list[Any]:
    refs: list[Any] = []

    def fake_create(ref: Any, settings: Any) -> FakeProvider:
        refs.append(ref)
        return provider

    monkeypatch.setattr(cli, "create_provider", fake_create)
    return refs


def test_run_prints_tool_activity_answer_and_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="c1", name="calculator", arguments={"expression": "6*7"})),
            text_response("The answer is 42."),
        ]
    )
    refs = use_fake(monkeypatch, provider)
    result = runner.invoke(app, ["run", "what is 6*7?"])
    assert result.exit_code == 0, result.output
    assert "→ calculator" in result.output
    assert "← 42" in result.output
    assert "The answer is 42." in result.output
    assert "completed · 2 steps" in result.output
    assert refs[0].model == "claude-opus-5-5"  # default model
    assert provider.requests[0].config.effort == "high"


def test_run_options_reach_the_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider([text_response("hi")])
    refs = use_fake(monkeypatch, provider)
    result = runner.invoke(
        app,
        [
            "run",
            "hi",
            "-m",
            "ollama:llama3",
            "--effort",
            "none",
            "--system",
            "terse",
            "--max-steps",
            "3",
        ],
    )
    assert result.exit_code == 0, result.output
    assert refs[0].provider == "ollama"
    sent = provider.requests[0].config
    assert (sent.model, sent.effort, sent.system) == ("llama3", None, "terse")
    assert "$0.0000" in result.output  # local models are free


def test_run_failure_exits_1_with_error(monkeypatch: pytest.MonkeyPatch) -> None:
    use_fake(monkeypatch, FakeProvider([ProviderError("no key", provider="x", retryable=False)]))
    result = runner.invoke(app, ["run", "hi"])
    assert result.exit_code == 1
    assert "no key" in result.output
    assert "error" in result.output


@pytest.mark.parametrize(
    ("args", "message"),
    [(["-m", "gpt-test"], "Prefix it"), (["--effort", "extreme"], "--effort must be")],
)
def test_run_bad_options_exit_2(args: list[str], message: str) -> None:
    result = runner.invoke(app, ["run", "hi", *args])
    assert result.exit_code == 2
    assert message in result.output


DEMO_REPO = Path(__file__).parents[1] / "examples" / "demo-repo"


def test_repo_mode_fixes_bug_in_copy_and_leaves_original(
    monkeypatch: pytest.MonkeyPatch, forkpoint_home: Path
) -> None:
    original = (DEMO_REPO / "paginate.py").read_text()
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="r", name="read_file", arguments={"path": "paginate.py"})),
            tool_response(
                ToolCall(
                    id="e",
                    name="edit_file",
                    arguments={
                        "path": "paginate.py",
                        "old_text": "start = page * per_page",
                        "new_text": "start = (page - 1) * per_page",
                    },
                )
            ),
            tool_response(
                ToolCall(
                    id="t",
                    name="run_shell",
                    arguments={"command": "python -m pytest -q -p no:cacheprovider"},
                )
            ),
            tool_response(
                ToolCall(id="p", name="run_shell", arguments={"command": "git push origin main"})
            ),
            text_response("Fixed the off-by-one in paginate()."),
        ]
    )
    use_fake(monkeypatch, provider)
    monkeypatch.setattr(cli, "_make_approver", lambda: None)
    result = runner.invoke(app, ["run", "fix the tests", "--repo", str(DEMO_REPO)])
    assert result.exit_code == 0, result.output
    assert "Working in a copy of your repo" in result.output
    assert "5 passed" in result.output  # tests ran in the sandbox copy
    assert "Blocked by policy" in result.output  # git push denied
    assert "your original repo was not modified" in result.output
    assert (DEMO_REPO / "paginate.py").read_text() == original
    copies = list((forkpoint_home / "sandboxes").glob("*/demo-repo/paginate.py"))
    assert len(copies) == 1
    assert "(page - 1) * per_page" in copies[0].read_text()
    # the coding prompt was used
    assert "coding agent" in (provider.requests[0].config.system or "")


def test_shell_command_needing_approval_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider(
        [
            tool_response(
                ToolCall(id="a", name="run_shell", arguments={"command": "pip --version"})
            ),
            text_response("done"),
        ]
    )
    use_fake(monkeypatch, provider)
    monkeypatch.setattr(cli, "_make_approver", cli.ConsoleApprover)
    result = runner.invoke(app, ["run", "check pip", "--repo", str(DEMO_REPO)], input="maybe\nn\n")
    assert result.exit_code == 0, result.output
    assert "run_shell needs approval" in result.output
    assert "Please answer y, n or a." in result.output
    assert "declined" in result.output


def test_custom_policy_and_budget_flags(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    policy = tmp_path / "policy.yaml"
    policy.write_text("default: deny\n")
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="a", name="calculator", arguments={"expression": "1+1"})),
            text_response("ok"),
        ]
    )
    use_fake(monkeypatch, provider)
    result = runner.invoke(app, ["run", "x", "--policy", str(policy), "--max-time", "30"])
    assert result.exit_code == 0, result.output
    assert "Blocked by policy" in result.output


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--sandbox", "vm"], "--sandbox must be"),
        (["--repo", "/definitely/missing"], "not a directory"),
        (["--max-cost", "1", "-m", "openai:unpriced"], "no price"),
    ],
)
def test_repo_mode_bad_options(
    args: list[str], message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_fake(monkeypatch, FakeProvider([]))
    result = runner.invoke(app, ["run", "hi", *args])
    assert result.exit_code == 2, result.output
    assert message in result.output


def test_bad_policy_file_exit_2(tmp_path: Path) -> None:
    bad = tmp_path / "p.yaml"
    bad.write_text("tools: [")
    result = runner.invoke(app, ["run", "hi", "--policy", str(bad)])
    assert result.exit_code == 2
    assert "not valid YAML" in result.output


def test_run_is_recorded_and_can_be_listed_shown_exported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="a", name="calculator", arguments={"expression": "6*7"})),
            text_response("The answer is 42."),
        ]
    )
    use_fake(monkeypatch, provider)
    result = runner.invoke(app, ["run", "what is 6*7?"])
    assert result.exit_code == 0, result.output
    assert "Recorded as " in result.output
    run_id = result.output.split("Recorded as ")[1].split()[0]

    listed = runner.invoke(app, ["runs"])
    assert listed.exit_code == 0
    assert run_id in listed.output
    assert "completed" in listed.output

    shown = runner.invoke(app, ["show", "last"])
    assert shown.exit_code == 0, shown.output
    assert f"Run {run_id}" in shown.output
    assert "Step 1" in shown.output
    assert "→ calculator" in shown.output
    assert "← 42" in shown.output
    assert "The answer is 42." in shown.output

    one_step = runner.invoke(app, ["show", run_id[-6:], "--step", "1"])
    assert "request: 1 messages" in one_step.output
    assert "Step 2" not in one_step.output

    out = tmp_path / "run.jsonl"
    exported = runner.invoke(app, ["export", run_id, "-o", str(out)])
    assert exported.exit_code == 0
    lines = out.read_text().splitlines()
    assert json.loads(lines[0])["type"] == "run.start"
    assert json.loads(lines[-1])["type"] == "run.end"
    to_stdout = runner.invoke(app, ["export", run_id])
    assert to_stdout.output.count("\n") == len(lines)


def test_show_marks_blocked_tools_and_missing_step(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="p", name="run_shell", arguments={"command": "git push"})),
            text_response("could not push"),
        ]
    )
    use_fake(monkeypatch, provider)
    monkeypatch.setattr(cli, "_make_approver", lambda: None)
    runner.invoke(app, ["run", "push it", "--repo", str(DEMO_REPO)])
    shown = runner.invoke(app, ["show", "last"])
    assert "policy deny → denied" in shown.output
    assert "git push" in shown.output
    missing = runner.invoke(app, ["show", "last", "--step", "9"])
    assert "has no step 9" in missing.output


def test_no_record_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    use_fake(monkeypatch, FakeProvider([text_response("hi")]))
    result = runner.invoke(app, ["run", "hi", "--no-record"])
    assert result.exit_code == 0
    assert "Recorded as" not in result.output
    assert "No runs recorded yet" in runner.invoke(app, ["runs"]).output


@pytest.mark.parametrize(
    "command", [["show", "nope"], ["export", "nope"], ["export", "last", "--format", "otlp"]]
)
def test_run_lookup_errors_exit_2(command: list[str]) -> None:
    result = runner.invoke(app, command)
    assert result.exit_code == 2


def _fix_script() -> list[Any]:
    return [
        tool_response(
            ToolCall(
                id="e",
                name="edit_file",
                arguments={
                    "path": "paginate.py",
                    "old_text": "start = page * per_page",
                    "new_text": "start = (page - 1) * per_page",
                },
            )
        ),
        tool_response(
            ToolCall(
                id="t",
                name="run_shell",
                arguments={"command": "python -m pytest -q -p no:cacheprovider"},
            )
        ),
        text_response("Fixed the off-by-one."),
    ]


def test_replay_fork_diff_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    use_fake(monkeypatch, FakeProvider(_fix_script()))
    monkeypatch.setattr(cli, "_make_approver", lambda: None)
    original = runner.invoke(app, ["run", "fix the tests", "--repo", str(DEMO_REPO)])
    assert original.exit_code == 0, original.output
    parent = original.output.split("Recorded as ")[1].split()[0]

    replayed = runner.invoke(app, ["replay", parent])
    assert replayed.exit_code == 0, replayed.output
    assert "✓" in replayed.output
    assert "identical: 3 steps, 0 model calls" in replayed.output

    files = runner.invoke(app, ["show", parent, "--step", "1", "--files"])
    assert "Files changed in step 1" in files.output
    assert "-    start = page * per_page" in files.output
    assert "+    start = (page - 1) * per_page" in files.output
    unchanged = runner.invoke(app, ["show", parent, "--step", "2", "--files"])
    assert "(no file changes)" in unchanged.output

    # fork at step 2 with another model: step 1 (the edit) is replayed, files restored
    live = FakeProvider([text_response("Different model: looks fixed to me.")])
    use_fake(monkeypatch, live)
    forked = runner.invoke(app, ["fork", parent, "--at", "2", "-m", "openai:gpt-test"])
    assert forked.exit_code == 0, forked.output
    assert "Files restored to step 2" in forked.output
    assert f"fork of {parent} at step 2" in forked.output
    assert len(live.requests) == 1
    child = forked.output.split("Recorded as ")[1].split()[0]
    copies = sorted(
        Path(forked.output.split("Files restored to step 2 in ")[1].split()[0]).glob("paginate.py")
    )
    assert "(page - 1) * per_page" in copies[0].read_text()

    compared = runner.invoke(app, ["diff", parent, child])
    assert compared.exit_code == 0, compared.output
    assert "b is a fork of the other at step 2" in compared.output
    assert "first differ at step 2" in compared.output
    assert "◀ first difference" in compared.output


def test_replay_reports_mismatch_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, forkpoint_home: Path
) -> None:
    use_fake(
        monkeypatch,
        FakeProvider(
            [
                tool_response(ToolCall(id="a", name="calculator", arguments={"expression": "1+1"})),
                text_response("2"),
            ]
        ),
    )
    run_id = runner.invoke(app, ["run", "add"]).output.split("Recorded as ")[1].split()[0]
    log = forkpoint_home / "runs" / f"{run_id}.jsonl"
    log.write_text(log.read_text().replace('"task":"add"', '"task":"subtract"', 1))
    result = runner.invoke(app, ["replay", run_id])
    assert result.exit_code == 1
    assert "✗" in result.output
    assert "diverged at step 1" in result.output
    lenient = runner.invoke(app, ["replay", run_id, "--lenient"])
    assert lenient.exit_code == 0
    assert "drift" in lenient.output


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["fork", "last", "--at", "9"], "can't fork at step 9"),
        (["fork", "nope", "--at", "1"], "No run matches"),
        (["fork", "last", "--at", "1", "-m", "gpt-x"], "Prefix it"),
        (["show", "last", "--files"], "--files needs --step"),
        (["replay", "nope"], "No run matches"),
    ],
)
def test_fork_and_replay_errors(
    args: list[str], message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_fake(monkeypatch, FakeProvider([text_response("hi")]))
    runner.invoke(app, ["run", "hi"])
    result = runner.invoke(app, args)
    assert result.exit_code == 2, result.output
    assert message in result.output


def test_fork_of_run_without_repo_and_no_snapshot_message(monkeypatch: pytest.MonkeyPatch) -> None:
    use_fake(
        monkeypatch,
        FakeProvider(
            [
                tool_response(ToolCall(id="a", name="calculator", arguments={"expression": "2*3"})),
                text_response("6"),
            ]
        ),
    )
    parent = runner.invoke(app, ["run", "times"]).output.split("Recorded as ")[1].split()[0]
    no_files = runner.invoke(app, ["show", parent, "--step", "1", "--files"])
    assert "No file snapshots" in no_files.output
    use_fake(monkeypatch, FakeProvider([text_response("six")]))
    forked = runner.invoke(app, ["fork", parent, "--at", "2"])
    assert forked.exit_code == 0, forked.output
    assert "Files restored" not in forked.output


def _looping_script(n: int) -> list[Any]:
    """n tool steps then a final answer; a summary reply precedes every step from step 6.

    Compaction keeps the last 4 assistant turns, so it can only start once 5 exist.
    """
    big = Usage(input_tokens=600, output_tokens=50)
    small = Usage(input_tokens=5, output_tokens=5)
    script: list[Any] = []
    for step in range(1, n + 2):
        if step >= 6:
            script.append(text_response(f"summary before {step}", usage=small))
        if step <= n:
            call = ToolCall(id=f"c{step}", name="calculator", arguments={"expression": f"{step}+1"})
            script.append(tool_response(call, usage=big))
        else:
            script.append(text_response("finished", usage=big))
    return script


def test_compaction_flag_and_show(monkeypatch: pytest.MonkeyPatch) -> None:
    use_fake(monkeypatch, FakeProvider(_looping_script(6)))
    result = runner.invoke(app, ["run", "count", "--context-window", "900"])
    assert result.exit_code == 0, result.output
    assert "finished" in result.output
    shown = runner.invoke(app, ["show", "last"])
    assert "context compacted before step 6" in shown.output
    assert "context compacted before step 7" in shown.output
    full = runner.invoke(app, ["show", "last", "--step", "6"])
    assert "summary before 7" in full.output
    assert runner.invoke(app, ["replay", "last"]).exit_code == 0


def test_no_compaction_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    script = [r for r in _looping_script(6) if not r.message.text.startswith("summary")]
    use_fake(monkeypatch, FakeProvider(script))
    result = runner.invoke(app, ["run", "count", "--context-window", "900", "--no-compaction"])
    assert result.exit_code == 0, result.output
    assert "context compacted" not in runner.invoke(app, ["show", "last"]).output


def test_project_notes_are_added_to_the_prompt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = tmp_path / "proj"
    repo.mkdir()
    (repo / "FORKPOINT.md").write_text("Always run `make check` before finishing.")
    provider = FakeProvider([text_response("ok")])
    use_fake(monkeypatch, provider)
    result = runner.invoke(app, ["run", "do it", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert "Using project notes from FORKPOINT.md" in result.output
    system = provider.requests[0].config.system or ""
    assert "coding agent" in system
    assert "# Project notes (FORKPOINT.md)" in system
    assert "make check" in system


def test_mcp_config_adds_tools(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    server = Path(__file__).parent / "fixtures" / "mcp_test_server.py"
    config = tmp_path / "mcp.json"
    config.write_text(
        json.dumps({"mcpServers": {"test": {"command": sys.executable, "args": [str(server)]}}})
    )
    policy = tmp_path / "policy.yaml"
    policy.write_text("default: ask\ntools:\n  calculator: allow\n  'test__*': allow\n")
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="m", name="test__add", arguments={"a": 1, "b": 2})),
            text_response("3"),
        ]
    )
    use_fake(monkeypatch, provider)
    result = runner.invoke(
        app, ["run", "add", "--mcp-config", str(config), "--policy", str(policy)]
    )
    assert result.exit_code == 0, result.output
    assert "MCP: 3 tools from test" in result.output
    assert "← 3" in result.output
    assert "test__add" in [s.name for s in provider.requests[0].tools]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("{", "not valid JSON"),
        ('{"mcpServers": {"x": {"command": "no-such-binary-xyz"}}}', "failed to start"),
    ],
)
def test_bad_mcp_config_exit_2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, content: str, message: str
) -> None:
    config = tmp_path / "mcp.json"
    config.write_text(content)
    use_fake(monkeypatch, FakeProvider([text_response("x")]))
    result = runner.invoke(app, ["run", "x", "--mcp-config", str(config)])
    assert result.exit_code == 2, result.output
    assert message in result.output


def test_eval_command_reports_saves_baseline_and_gates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bench = make_bench(tmp_path / "bench")
    current = {"provider": good()}
    monkeypatch.setattr(cli, "create_provider", lambda ref, settings: current["provider"])
    out, baseline, summary = tmp_path / "out", tmp_path / "baseline.json", tmp_path / "summary.md"

    first = runner.invoke(
        app,
        [
            "eval",
            str(bench),
            "--trials",
            "2",
            "--output",
            str(out),
            "--save-baseline",
            str(baseline),
        ],
    )
    assert first.exit_code == 0, first.output
    assert "✓ fix-add · claude-opus-5-5 · trial 1" in first.output
    assert (out / "report.md").read_text().startswith("## Forkpoint eval: bench")
    assert json.loads((out / "report.json").read_text())["trials"] == 2
    assert json.loads(baseline.read_text())["models"]["claude-opus-5-5"]["pass_rate"] == 100.0
    assert "completed" in runner.invoke(app, ["runs"]).output  # trials were recorded

    current["provider"] = bad()
    second = runner.invoke(
        app,
        [
            "eval",
            str(bench),
            "--compare",
            str(baseline),
            "--summary-file",
            str(summary),
            "--no-record",
        ],
    )
    assert second.exit_code == 1, second.output
    assert "regressed" in second.output
    assert "❌ regression" in summary.read_text()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["eval", "/no/such/bench"], "no eval tasks"),
        (["eval", "BENCH", "--models", "gpt-x"], "Prefix it"),
        (["eval", "BENCH", "--sandbox", "vm"], "--sandbox must be"),
        (["eval", "BENCH", "--compare", "/no/baseline.json"], "cannot use baseline"),
    ],
)
def test_eval_command_errors(tmp_path: Path, args: list[str], message: str) -> None:
    bench = make_bench(tmp_path / "bench")
    result = runner.invoke(app, [str(bench) if a == "BENCH" else a for a in args])
    assert result.exit_code == 2, result.output
    assert message in result.output


class _OTLPReceiver:
    """A minimal OTLP/HTTP endpoint that records POSTs (or rejects them)."""

    def __init__(self, status: int = 200) -> None:
        received: list[tuple[str, str, int]] = []
        self.received = received

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", 0))
                self.rfile.read(length)
                received.append((self.path, self.headers.get("Content-Type", ""), length))
                self.send_response(status)
                self.end_headers()

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def test_export_otlp_and_auto_export(monkeypatch: pytest.MonkeyPatch) -> None:
    receiver = _OTLPReceiver()
    try:
        use_fake(monkeypatch, FakeProvider([text_response("hi")]))
        runner.invoke(app, ["run", "hi"])
        result = runner.invoke(
            app, ["export", "last", "--format", "otlp", "--endpoint", receiver.url]
        )
        assert result.exit_code == 0, result.output
        assert "Sent 2 spans" in result.output
        path, content_type, size = receiver.received[0]
        assert path == "/v1/traces"
        assert content_type == "application/x-protobuf"
        assert size > 0

        monkeypatch.setenv("FORKPOINT_OTEL_ENDPOINT", receiver.url)
        use_fake(monkeypatch, FakeProvider([text_response("again")]))
        assert runner.invoke(app, ["run", "again"]).exit_code == 0
        assert len(receiver.received) == 2  # exported automatically
    finally:
        receiver.close()


def test_export_otlp_rejected_and_bad_format(monkeypatch: pytest.MonkeyPatch) -> None:
    receiver = _OTLPReceiver(status=400)
    try:
        use_fake(monkeypatch, FakeProvider([text_response("hi")]))
        monkeypatch.setenv("FORKPOINT_OTEL_ENDPOINT", receiver.url)
        run = runner.invoke(app, ["run", "hi"])
        assert run.exit_code == 0  # a failed export never fails the run
        assert "Trace export failed" in run.output
        result = runner.invoke(app, ["export", "last", "--format", "otlp"])
        assert result.exit_code == 1
        assert "did not accept" in result.output
    finally:
        receiver.close()
    assert runner.invoke(app, ["export", "last", "--format", "xml"]).exit_code == 2


def test_ui_command_starts_the_viewer(monkeypatch: pytest.MonkeyPatch) -> None:
    started: dict[str, Any] = {}
    opened: list[str] = []
    monkeypatch.setattr(
        cli.uvicorn,
        "run",
        lambda app_, host, port, log_level: started.update(host=host, port=port, app=app_),
    )
    monkeypatch.setattr(
        cli.threading,
        "Timer",
        lambda delay, fn, args: type("T", (), {"start": lambda self: opened.append(args[0])})(),
    )
    result = runner.invoke(app, ["ui", "--port", "7878"])
    assert result.exit_code == 0, result.output
    assert "Forkpoint viewer on http://127.0.0.1:7878/" in result.output
    assert started["port"] == 7878
    assert opened == ["http://127.0.0.1:7878/"]

    exposed = runner.invoke(app, ["ui", "--host", "0.0.0.0", "--no-open"])
    assert "no authentication" in exposed.output
    assert started["host"] == "0.0.0.0"
    assert len(opened) == 1


def test_eval_reports_are_saved_for_the_viewer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, forkpoint_home: Path
) -> None:
    bench = make_bench(tmp_path / "bench")
    monkeypatch.setattr(cli, "create_provider", lambda ref, settings: good())
    assert runner.invoke(app, ["eval", str(bench), "--no-record"]).exit_code == 0
    saved = list((forkpoint_home / "evals").glob("*-bench.json"))
    assert len(saved) == 1
    assert json.loads(saved[0].read_text())["suite"] == "bench"


def test_fork_and_files_work_when_data_lives_under_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, forkpoint_home: Path
) -> None:
    """Regression: logs store the home folder as "~"; readers must expand it again."""
    monkeypatch.setenv("HOME", str(tmp_path))  # FORKPOINT_HOME (forkpoint_home) is under it
    use_fake(monkeypatch, FakeProvider(_fix_script()))
    monkeypatch.setattr(cli, "_make_approver", lambda: None)
    parent = runner.invoke(app, ["run", "fix the tests", "--repo", str(DEMO_REPO)])
    assert parent.exit_code == 0, parent.output
    run_id = parent.output.split("Recorded as ")[1].split()[0]
    start = json.loads((forkpoint_home / "runs" / f"{run_id}.jsonl").read_text().splitlines()[0])
    assert start["payload"]["workspace"].startswith("~/")  # home redacted in the log

    files = runner.invoke(app, ["show", run_id, "--step", "1", "--files"])
    assert "+    start = (page - 1) * per_page" in files.output, files.output

    use_fake(monkeypatch, FakeProvider([text_response("forked")]))
    forked = runner.invoke(app, ["fork", run_id, "--at", "2"])
    assert forked.exit_code == 0, forked.output
    assert "Files restored to step 2" in forked.output


def test_live_output_keeps_square_brackets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Regression: Rich treated "[...]" in tool output, prompts and errors as style tags."""
    repo = tmp_path / "proj"
    repo.mkdir()
    (repo / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath = ["."]\n')
    provider = FakeProvider(
        [
            tool_response(ToolCall(id="r", name="read_file", arguments={"path": "pyproject.toml"})),
            tool_response(
                ToolCall(id="s", name="run_shell", arguments={"command": "printf '[x] list[str]'"})
            ),
            text_response("Use list[str] here."),
        ]
    )
    use_fake(monkeypatch, provider)
    monkeypatch.setattr(cli, "_make_approver", cli.ConsoleApprover)
    result = runner.invoke(app, ["run", "check", "--repo", str(repo)], input="y\n")
    assert result.exit_code == 0, result.output
    assert "[tool.pytest.ini_options]" in result.output  # tool result preview
    assert "Allow? [y]es / [n]o / [a]lways:" in result.output  # approval prompt
    assert "printf '[x] list[str]'" in result.output  # approval panel
    assert "← exit code 0 stdout: [x] list[str]" in result.output


def test_error_messages_keep_square_brackets(monkeypatch: pytest.MonkeyPatch) -> None:
    use_fake(
        monkeypatch,
        FakeProvider(
            [ProviderError("invalid value [foo] for list[str]", provider="x", retryable=False)]
        ),
    )
    result = runner.invoke(app, ["run", "hi"])
    assert "invalid value [foo] for list[str]" in result.output


def test_demo_repo_notes_tell_the_agent_how_to_run_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider([text_response("ok")])
    use_fake(monkeypatch, provider)
    result = runner.invoke(app, ["run", "fix it", "--repo", str(DEMO_REPO)])
    assert "Using project notes from FORKPOINT.md" in result.output
    assert "uvx pytest -q" in (provider.requests[0].config.system or "")


def _judge_tasks(tmp_path: Path) -> Path:
    bench = make_bench(tmp_path / "bench")
    task = bench / "fix-add" / "task.yaml"
    task.write_text(task.read_text() + "  - type: llm_judge\n    rubric: Minimal fix?\n")
    return bench


def test_eval_stops_early_when_the_judge_cannot_be_used(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent = good()

    class NoKeyJudge:
        name = "anthropic"

        async def complete(self, *args: Any) -> Any:
            raise ProviderError(
                "No Anthropic credentials found.", provider="anthropic", retryable=False
            )

    def factory(ref: Any, settings: Any) -> Any:
        return NoKeyJudge() if ref.provider == "anthropic" else agent

    monkeypatch.setattr(cli, "create_provider", factory)
    bench = _judge_tasks(tmp_path)
    result = runner.invoke(app, ["eval", str(bench), "--models", "openai:gpt-x", "--no-record"])
    assert result.exit_code == 2, result.output
    assert "No Anthropic credentials found." in result.output
    assert "--judge-model" in result.output
    assert agent.calls == 0


def test_eval_judge_model_comes_from_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, forkpoint_home: Path
) -> None:
    forkpoint_home.mkdir(parents=True)
    (forkpoint_home / "config.toml").write_text('judge_model = "openai:judge-x"\n')
    seen: list[str] = []

    def factory(ref: Any, settings: Any) -> Any:
        seen.append(ref.qualified)
        if ref.model == "judge-x":
            judge = good()

            async def verdict(*args: Any) -> Any:
                return text_response('{"pass": true, "reason": "fine"}')

            judge.complete = verdict  # type: ignore[method-assign]
            return judge
        return good()

    monkeypatch.setattr(cli, "create_provider", factory)
    bench = _judge_tasks(tmp_path)
    result = runner.invoke(
        app, ["eval", str(bench), "--models", "openai:gpt-x", "--task", "fix-*", "--no-record"]
    )
    assert result.exit_code == 0, result.output
    assert "openai:judge-x" in seen
    assert "anthropic:claude-opus-5-5" not in seen
