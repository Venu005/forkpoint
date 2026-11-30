"""Where runs live: ``runs.db`` (SQLite) for summaries, ``runs/<id>.jsonl`` for events.

The JSONL file is the source of truth and is appended (and flushed) one event at a
time, so a crash still leaves everything up to that point. SQLite holds one row per run
for fast listing and filtering.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from forkpoint.errors import ForkpointError
from forkpoint.record.events import Event

if TYPE_CHECKING:
    from pathlib import Path

SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id            TEXT PRIMARY KEY,
    created_at    TEXT NOT NULL,
    finished_at   TEXT,
    task          TEXT NOT NULL,
    model         TEXT NOT NULL,
    status        TEXT NOT NULL,
    steps         INTEGER NOT NULL DEFAULT 0,
    total_tokens  INTEGER NOT NULL DEFAULT 0,
    cost_usd      REAL,
    duration_s    REAL,
    error         TEXT,
    repo          TEXT,
    sandbox       TEXT,
    workspace     TEXT,
    parent_run_id TEXT,
    fork_step     INTEGER
);
CREATE INDEX IF NOT EXISTS runs_created ON runs (created_at);
CREATE INDEX IF NOT EXISTS runs_status ON runs (status);
"""
_COLUMNS = (
    "id, created_at, finished_at, task, model, status, steps, total_tokens, cost_usd, "
    "duration_s, error, repo, sandbox, workspace, parent_run_id, fork_step"
)


class RunNotFoundError(ForkpointError):
    """No run (or more than one run) matches the given id."""


class RunSummary(BaseModel):
    """One row of ``runs.db``."""

    model_config = ConfigDict(frozen=True)

    id: str
    created_at: datetime
    finished_at: datetime | None = None
    task: str
    model: str
    status: str
    steps: int = 0
    total_tokens: int = 0
    cost_usd: float | None = None
    duration_s: float | None = None
    error: str | None = None
    repo: str | None = None
    sandbox: str | None = None
    workspace: str | None = None
    parent_run_id: str | None = None
    fork_step: int | None = None


def new_run_id(now: datetime | None = None) -> str:
    """A readable, time-sortable id like ``20261130-081500-a1b2c3``."""
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid4().hex[:6]}"


class RunStore:
    """Reads and writes recorded runs under ``home``."""

    def __init__(self, home: Path) -> None:
        """Open (and create if needed) the store in ``home``."""
        self.home = home
        self.runs_dir = home / "runs"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = home / "runs.db"
        with closing(self._connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def snapshot_dir(self, run_id: str) -> Path:
        """Bare git repository holding a run's workspace snapshots."""
        return self.home / "workspaces" / f"{run_id}.git"

    def events_path(self, run_id: str) -> Path:
        """Path of a run's JSONL event log."""
        return self.runs_dir / f"{run_id}.jsonl"

    # -- writing -----------------------------------------------------------------

    def create_run(
        self,
        *,
        task: str,
        model: str,
        repo: str | None = None,
        sandbox: str | None = None,
        workspace: str | None = None,
        parent_run_id: str | None = None,
        fork_step: int | None = None,
    ) -> RunSummary:
        """Register a new run with status ``running``."""
        summary = RunSummary(
            id=new_run_id(),
            created_at=datetime.now(UTC),
            task=task,
            model=model,
            status="running",
            repo=repo,
            sandbox=sandbox,
            workspace=workspace,
            parent_run_id=parent_run_id,
            fork_step=fork_step,
        )
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO runs (id, created_at, task, model, status, repo, sandbox, "
                "workspace, parent_run_id, fork_step) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    summary.id,
                    summary.created_at.isoformat(),
                    task,
                    model,
                    summary.status,
                    repo,
                    sandbox,
                    workspace,
                    parent_run_id,
                    fork_step,
                ),
            )
        self.events_path(summary.id).touch()
        return summary

    def append_event(self, event: Event) -> None:
        """Append one event to the run's log and flush it to disk."""
        with self.events_path(event.run_id).open("a", encoding="utf-8") as handle:
            handle.write(event.to_json() + "\n")
            handle.flush()

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        steps: int,
        total_tokens: int,
        cost_usd: float | None,
        duration_s: float,
        error: str | None = None,
    ) -> None:
        """Store a run's final status and totals."""
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE runs SET status=?, steps=?, total_tokens=?, cost_usd=?, duration_s=?, "
                "error=?, finished_at=? WHERE id=?",
                (
                    status,
                    steps,
                    total_tokens,
                    cost_usd,
                    duration_s,
                    error,
                    datetime.now(UTC).isoformat(),
                    run_id,
                ),
            )

    # -- reading -----------------------------------------------------------------

    def list_runs(
        self, *, status: str | None = None, model: str | None = None, limit: int = 20
    ) -> list[RunSummary]:
        """Newest runs first, optionally filtered by status and model substring."""
        query = f"SELECT {_COLUMNS} FROM runs WHERE 1=1"  # noqa: S608 - constant columns
        params: list[str | int] = []
        if status:
            query += " AND status = ?"
            params.append(status)
        if model:
            query += " AND model LIKE ?"
            params.append(f"%{model}%")
        query += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(limit)
        with closing(self._connect()) as db:
            return [RunSummary(**dict(row)) for row in db.execute(query, params)]

    def list_children(self, run_id: str) -> list[RunSummary]:
        """Runs forked from ``run_id``, oldest first."""
        with closing(self._connect()) as db:
            rows = db.execute(
                f"SELECT {_COLUMNS} FROM runs WHERE parent_run_id = ? "  # noqa: S608
                "ORDER BY created_at, id",
                (run_id,),
            )
            return [RunSummary(**dict(row)) for row in rows]

    def resolve_id(self, ref: str) -> str:
        """Turn ``last``, a full id, an id prefix or the random suffix into one run id.

        Raises:
            RunNotFoundError: Nothing matches, or the reference is ambiguous.
        """
        with closing(self._connect()) as db:
            if ref in {"last", "latest"}:
                row = db.execute(
                    "SELECT id FROM runs ORDER BY created_at DESC, id DESC LIMIT 1"
                ).fetchone()
                if row is None:
                    raise RunNotFoundError("No runs recorded yet.")
                return str(row["id"])
            rows = db.execute(
                "SELECT id FROM runs WHERE id LIKE ? OR id LIKE ? ORDER BY id",
                (f"{ref}%", f"%-{ref}"),
            ).fetchall()
        ids = [str(row["id"]) for row in rows]
        if ref in ids:
            return ref
        if not ids:
            raise RunNotFoundError(f"No run matches {ref!r}. See `forkpoint runs`.")
        if len(ids) > 1:
            shown = ", ".join(ids[:5]) + (" ..." if len(ids) > 5 else "")
            raise RunNotFoundError(f"{ref!r} matches {len(ids)} runs: {shown}")
        return ids[0]

    def get_run(self, ref: str) -> RunSummary:
        """The summary of the run ``ref`` resolves to."""
        run_id = self.resolve_id(ref)
        with closing(self._connect()) as db:
            row = db.execute(
                f"SELECT {_COLUMNS} FROM runs WHERE id = ?",  # noqa: S608 - constant columns
                (run_id,),
            ).fetchone()
        return RunSummary(**dict(row))

    def read_events(self, ref: str) -> list[Event]:
        """All events of a run, in order. A truncated last line (crash) is skipped."""
        path = self.events_path(self.resolve_id(ref))
        events: list[Event] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                events.append(Event.model_validate_json(line))
            except ValueError:
                break  # partial line from an interrupted write
        return events
