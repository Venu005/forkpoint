from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from forkpoint.evals.report import EvalReport, TaskInfo, TrialResult
from forkpoint.loop import RunConfig
from forkpoint.models import ToolCall
from forkpoint.policy import GuardedTools, Policy
from forkpoint.providers.fake import FakeProvider, text_response, tool_response
from forkpoint.record.events import Event
from forkpoint.record.recorder import run_recorded
from forkpoint.record.redact import Redactor
from forkpoint.record.store import RunStore
from forkpoint.replay.cassette import Cassette
from forkpoint.replay.fork import ForkOverrides, plan_fork, restore_workspace, run_fork
from forkpoint.sandbox.shell import LocalShell
from forkpoint.sandbox.workspace import prepare_workspace
from forkpoint.tools import ToolRegistry
from forkpoint.tools.workspace import workspace_tools
from forkpoint.ui.api import create_app, run_view

FIXTURES = Path(__file__).parents[1] / "fixtures" / "runs"
POLICY = Policy.from_yaml("default: allow\ntools:\n  run_shell: deny\n")


def load(name: str) -> list[Event]:
    lines = (FIXTURES / f"{name}.jsonl").read_text().splitlines()
    return [Event.model_validate_json(line) for line in lines if line]


async def record_repo_run(store: RunStore, tmp_path: Path) -> str:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "notes.txt").write_text("v0\n")
    ws = prepare_workspace(repo, "workdir", store.home / "sandboxes")
    gate = GuardedTools(ToolRegistry(workspace_tools(ws, LocalShell(ws.root))), POLICY)
    script = [
        tool_response(
            ToolCall(id="w", name="write_file", arguments={"path": "notes.txt", "content": "v1\n"}),
            ToolCall(id="s", name="run_shell", arguments={"command": "git push"}),
        ),
        text_response("Updated the notes."),
    ]
    run_id, _ = await run_recorded(
        "update notes",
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


@pytest.fixture
async def setup(tmp_path: Path) -> tuple[TestClient, RunStore, str, Path]:
    store = RunStore(tmp_path / "home")
    run_id = await record_repo_run(store, tmp_path)
    evals = tmp_path / "home" / "evals"
    evals.mkdir()
    report = EvalReport(
        suite="bench",
        models=["claude-opus-5-5"],
        trials=1,
        tasks=[TaskInfo(id="t1", difficulty="easy")],
        results=[TrialResult(task_id="t1", difficulty="easy", model="claude-opus-5-5", trial=1,
                             passed=True, stop_reason="completed", run_id=run_id)],
    )  # fmt: skip
    (evals / "20261130-120000-bench.json").write_text(report.model_dump_json())
    (evals / "broken.json").write_text("{not json")
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><title>Forkpoint app</title>")
    client = TestClient(create_app(store, evals_dir=evals, static_dir=static))
    return client, store, run_id, tmp_path


def test_run_view_shapes_steps() -> None:
    view = run_view(load("parallel-with-denial"))
    assert view["task"].startswith("Compute 2+2")
    first = view["steps"][0]
    assert first["response"]["finish_reason"] == "tool_use"
    names = [c["name"] for c in first["tool_calls"]]
    assert names == ["calculator", "current_time", "calculator"]
    denied = first["tool_calls"][1]
    assert denied["decision"]["outcome"] == "denied"
    assert denied["result"]["is_error"] is True
    assert view["end"]["stop_reason"] == "completed"
    compacted = run_view(load("compaction"))
    assert [s["step"] for s in compacted["steps"] if s["compaction"]] == [3, 4, 5]
    assert compacted["steps"][2]["request"]["reset"] is True
    errored = run_view(load("provider-error"))
    assert "Overloaded" in errored["steps"][1]["error"]
    with pytest.raises(ValueError, match="not a Forkpoint run log"):
        run_view([])


async def test_runs_endpoints(setup: tuple[TestClient, RunStore, str, Path]) -> None:
    client, _, run_id, _ = setup
    runs = client.get("/api/runs").json()
    assert [r["id"] for r in runs] == [run_id]
    assert client.get("/api/runs", params={"status": "error"}).json() == []

    detail = client.get(f"/api/runs/{run_id[-6:]}").json()
    assert detail["summary"]["id"] == run_id
    assert detail["view"]["snapshots"] is True
    assert detail["view"]["steps"][0]["tool_calls"][1]["decision"]["outcome"] == "denied"
    assert detail["children"] == []

    events = client.get(f"/api/runs/{run_id}/events").json()
    assert events[0]["type"] == "run.start"

    missing = client.get("/api/runs/nope")
    assert missing.status_code == 404
    assert "No run matches" in missing.json()["detail"]
    assert client.get("/api/meta").json()["version"]


async def test_files_replay_and_diff(setup: tuple[TestClient, RunStore, str, Path]) -> None:
    client, store, run_id, _ = setup
    files = client.get(f"/api/runs/{run_id}/steps/1/files").json()
    assert "-v0" in files["diff"]
    assert "+v1" in files["diff"]
    assert client.get(f"/api/runs/{run_id}/steps/2/files").json()["diff"] == ""
    assert client.get(f"/api/runs/{run_id}/steps/9/files").status_code == 404

    replay = client.post(f"/api/runs/{run_id}/replay").json()
    assert replay["identical"] is True
    assert replay["summary"] == "identical: 2 steps, 0 model calls"

    plan = plan_fork(Cassette.from_events(store.read_events(run_id)), 2, ForkOverrides())
    ws = await restore_workspace(store, plan, store.home / "sandboxes")
    assert ws is not None
    gate = GuardedTools(ToolRegistry(workspace_tools(ws, LocalShell(ws.root))), POLICY)
    fork_id, _ = await run_fork(
        plan,
        store=store,
        provider=FakeProvider([text_response("Different ending.")]),
        tools=gate,
        redactor=Redactor(),
        workspace=ws,
    )
    assert [c["id"] for c in client.get(f"/api/runs/{run_id}").json()["children"]] == [fork_id]
    assert client.get(f"/api/runs/{fork_id}").json()["view"]["parent_run_id"] == run_id

    diff = client.get("/api/diff", params={"a": run_id, "b": fork_id}).json()
    assert diff["first_divergence"] == 2
    assert diff["steps"][0]["same"] is True
    assert diff["steps"][1]["b_text"] == "reply: Different ending."
    assert diff["related"] == "b is a fork of the other at step 2"


async def test_evals_and_static(setup: tuple[TestClient, RunStore, str, Path]) -> None:
    client, _, run_id, _ = setup
    listed = client.get("/api/evals").json()
    assert [e["name"] for e in listed] == ["20261130-120000-bench"]  # broken file skipped
    assert listed[0]["pass_rates"] == {"claude-opus-5-5": 100.0}
    report = client.get("/api/evals/20261130-120000-bench").json()
    assert report["summaries"][0]["pass_rate"] == 100.0
    assert report["results"][0]["run_id"] == run_id
    assert client.get("/api/evals/nope").status_code == 404
    assert client.get("/api/evals/..%2Fsecret").status_code == 404

    assert "Forkpoint app" in client.get("/").text
    assert client.get("/../pyproject.toml").status_code == 404


def test_without_built_frontend(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "home")
    client = TestClient(
        create_app(store, evals_dir=tmp_path / "evals", static_dir=tmp_path / "none")
    )
    page = client.get("/")
    assert "hasn't been built" in page.text
    assert client.get("/api/evals").json() == []


async def test_files_endpoint_expands_home_in_recorded_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: recorded workspace paths use "~" for the home folder."""
    monkeypatch.setenv("HOME", str(tmp_path))
    store = RunStore(tmp_path / "home")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "notes.txt").write_text("v0\n")
    ws = prepare_workspace(repo, "workdir", store.home / "sandboxes")
    gate = GuardedTools(ToolRegistry(workspace_tools(ws, LocalShell(ws.root))), POLICY)
    script = [
        tool_response(
            ToolCall(id="w", name="write_file", arguments={"path": "notes.txt", "content": "v1\n"})
        ),
        text_response("done"),
    ]
    run_id, _ = await run_recorded(
        "edit", RunConfig(model="claude-opus-5-5"), FakeProvider(script), gate,
        store=store, redactor=Redactor.from_environment(), gate=gate,
        repo=str(repo), sandbox="workdir", workspace=str(ws.root), snapshot_root=ws.root,
    )  # fmt: skip
    client = TestClient(
        create_app(store, evals_dir=tmp_path / "evals", static_dir=tmp_path / "none")
    )
    assert client.get(f"/api/runs/{run_id}").json()["view"]["workspace"].startswith("~/")
    files = client.get(f"/api/runs/{run_id}/steps/1/files").json()
    assert files["diff"] is not None, files
    assert "+v1" in files["diff"]
