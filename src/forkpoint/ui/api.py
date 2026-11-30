"""The viewer's HTTP API (FastAPI) and static file serving.

JSON lives under ``/api``. Run details are shaped here by :func:`run_view`, which reuses
the recorded event format directly, so the browser never parses traces itself.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from forkpoint import __version__
from forkpoint.evals.report import EvalReport
from forkpoint.record.events import Event, EventType
from forkpoint.record.redact import local_path
from forkpoint.record.store import RunNotFoundError
from forkpoint.replay.cassette import Cassette
from forkpoint.replay.diff import diff_runs
from forkpoint.replay.replayer import replay_events
from forkpoint.replay.snapshot import SnapshotError, WorkspaceSnapshots

if TYPE_CHECKING:
    from collections.abc import Sequence

    from forkpoint.record.store import RunStore

STATIC_DIR = Path(__file__).parent / "static"
_NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>Forkpoint</title>
<body style="font-family: system-ui; max-width: 40rem; margin: 4rem auto; line-height: 1.5">
<h1>Forkpoint viewer</h1>
<p>The web app hasn't been built in this checkout. Build it once with:</p>
<pre>npm --prefix ui/web ci && npm --prefix ui/web run build</pre>
<p>The JSON API is available under <a href="/api/runs">/api</a>.</p></body>"""


def _text_of(message: dict[str, Any]) -> str:
    return "\n".join(
        block["text"] for block in message.get("content", []) if block.get("type") == "text"
    )


def run_view(events: Sequence[Event]) -> dict[str, Any]:
    """A run shaped for display: one entry per step with its reply, tool calls and decisions."""
    if not events or events[0].type is not EventType.RUN_START:
        raise ValueError("not a Forkpoint run log: the first event must be run.start")
    start = events[0].payload
    steps: dict[int, dict[str, Any]] = {}
    requests: dict[int, int] = {}  # request seq -> step (normal requests only)
    calls: dict[str, dict[str, Any]] = {}
    end: dict[str, Any] | None = None

    def step(number: int) -> dict[str, Any]:
        return steps.setdefault(
            number,
            {"step": number, "request": None, "response": None, "error": None,
             "tool_calls": [], "compaction": None},
        )  # fmt: skip

    for event in events[1:]:
        payload = event.payload
        compaction_call = payload.get("purpose") == "compaction"
        if event.type is EventType.LLM_REQUEST and not compaction_call:
            requests[event.seq] = event.step
            step(event.step)["request"] = {
                "message_count": payload.get("message_count"),
                "request_hash": payload.get("request_hash"),
                "snapshot": payload.get("workspace_snapshot"),
                "reset": bool(payload.get("reset")),
            }
        elif event.type is EventType.LLM_RESPONSE and event.parent_seq in requests:
            response = payload["response"]
            step(requests[event.parent_seq])["response"] = {
                "text": _text_of(response["message"]),
                "finish_reason": response.get("finish_reason"),
                "model": response.get("model"),
                "usage": response.get("usage", {}),
                "duration_ms": payload.get("duration_ms"),
            }
        elif event.type is EventType.ERROR and not compaction_call:
            target = requests.get(event.parent_seq or -1, event.step)
            step(target)["error"] = payload.get("message")
        elif event.type is EventType.TOOL_CALL:
            call = payload["call"]
            entry = {
                "id": call["id"],
                "name": call["name"],
                "arguments": call.get("arguments", {}),
                "decision": None,
                "result": None,
            }
            calls[call["id"]] = entry
            step(event.step)["tool_calls"].append(entry)
        elif event.type is EventType.POLICY_DECISION:
            decided = calls.get(str(payload.get("tool_call_id")))
            if decided is not None:
                decided["decision"] = {
                    k: payload.get(k) for k in ("action", "reason", "outcome", "approval")
                }
        elif event.type is EventType.TOOL_RESULT:
            result = payload["result"]
            finished = calls.get(str(result.get("tool_call_id")))
            if finished is not None:
                finished["result"] = {
                    "content": result.get("content", ""),
                    "is_error": bool(result.get("is_error")),
                    "duration_ms": payload.get("duration_ms"),
                }
        elif event.type is EventType.CONTEXT_COMPACTION:
            step(int(payload.get("before_step", event.step)))["compaction"] = {
                k: payload.get(k)
                for k in (
                    "before_tokens",
                    "after_tokens",
                    "removed_messages",
                    "kept_messages",
                    "summary",
                )
            }
        elif event.type is EventType.RUN_END:
            end = payload

    return {
        "task": start.get("task", ""),
        "config": start.get("config", {}),
        "sandbox": start.get("sandbox"),
        "workspace": start.get("workspace"),
        "snapshots": bool(start.get("snapshots")),
        "parent_run_id": start.get("parent_run_id"),
        "fork_step": start.get("fork_step"),
        "steps": [steps[n] for n in sorted(steps) if n > 0],
        "end": end,
    }


def _jsonable(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    return value


def create_app(  # noqa: PLR0915 - one nested function per route
    store: RunStore, *, evals_dir: Path, static_dir: Path = STATIC_DIR
) -> FastAPI:
    """The viewer app: ``/api`` JSON plus the built React app (if present)."""
    app = FastAPI(title="Forkpoint viewer", version=__version__, docs_url="/api/docs")

    def load(ref: str) -> tuple[str, list[Event]]:
        try:
            run_id = store.resolve_id(ref)
            return run_id, store.read_events(run_id)
        except RunNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/meta")
    def meta() -> dict[str, Any]:
        return {"version": __version__, "home": str(store.home)}

    @app.get("/api/runs")
    def list_runs(
        status: str | None = None,
        model: str | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        return [
            r.model_dump(mode="json")
            for r in store.list_runs(status=status, model=model, limit=limit)
        ]

    @app.get("/api/runs/{ref}")
    def get_run(ref: str) -> dict[str, Any]:
        run_id, events = load(ref)
        return {
            "summary": store.get_run(run_id).model_dump(mode="json"),
            "view": run_view(events),
            "children": [c.model_dump(mode="json") for c in store.list_children(run_id)],
        }

    @app.get("/api/runs/{ref}/events")
    def get_events(ref: str) -> list[dict[str, Any]]:
        _, events = load(ref)
        return [e.model_dump(mode="json") for e in events]

    @app.get("/api/runs/{ref}/steps/{number}/files")
    async def step_files(ref: str, number: int) -> dict[str, Any]:
        run_id, events = load(ref)
        cassette = Cassette.from_events(events)
        steps = cassette.steps
        if not 1 <= number <= len(steps):
            raise HTTPException(status_code=404, detail=f"run has no step {number}")
        before = steps[number - 1].snapshot
        after = steps[number].snapshot if number < len(steps) else cassette.final_snapshot
        workspace = cassette.start.get("workspace")
        if not workspace or not before or not after:
            return {"diff": None, "reason": "no file snapshots for this step"}
        snaps = WorkspaceSnapshots(local_path(str(workspace)), store.snapshot_dir(run_id))
        try:
            return {"diff": await snaps.diff(before, after), "reason": None}
        except SnapshotError as exc:
            return {"diff": None, "reason": str(exc)}

    @app.post("/api/runs/{ref}/replay")
    async def replay(ref: str, strict: bool = True) -> dict[str, Any]:
        _, events = load(ref)
        return _jsonable(await replay_events(events, strict=strict))  # type: ignore[no-any-return]

    @app.get("/api/diff")
    def diff(a: str, b: str) -> dict[str, Any]:
        _, a_events = load(a)
        _, b_events = load(b)
        result = diff_runs(a_events, b_events)
        data: dict[str, Any] = _jsonable(result)
        data["first_divergence"] = result.first_divergence
        for row, step in zip(data["steps"], result.steps, strict=True):
            row["same"] = step.same
            row["a_text"] = step.a.describe() if step.a else None
            row["b_text"] = step.b.describe() if step.b else None
        return data

    @app.get("/api/evals")
    def list_evals() -> list[dict[str, Any]]:
        reports = []
        for path in sorted(evals_dir.glob("*.json"), reverse=True):
            try:
                report = EvalReport.model_validate_json(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            reports.append(
                {
                    "name": path.stem,
                    "suite": report.suite,
                    "created_at": report.created_at.isoformat(),
                    "models": report.models,
                    "trials": report.trials,
                    "tasks": len(report.tasks),
                    "pass_rates": {m: report.summary(m).pass_rate for m in report.models},
                }
            )
        return reports

    @app.get("/api/evals/{name}")
    def get_eval(name: str) -> dict[str, Any]:
        path = evals_dir / f"{name}.json"
        if "/" in name or ".." in name or not path.is_file():
            raise HTTPException(status_code=404, detail=f"no eval report {name!r}")
        report = EvalReport.model_validate_json(path.read_text(encoding="utf-8"))
        data = json.loads(report.model_dump_json())
        data["summaries"] = [report.summary(m).model_dump(mode="json") for m in report.models]
        return data  # type: ignore[no-any-return]

    if (static_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
    else:

        @app.get("/", response_class=HTMLResponse)
        def not_built() -> str:
            return _NOT_BUILT

    return app
