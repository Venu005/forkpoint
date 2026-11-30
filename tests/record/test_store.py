import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from forkpoint.record.events import Event, EventType
from forkpoint.record.store import SCHEMA_VERSION, RunNotFoundError, RunStore, new_run_id


@pytest.fixture
def store(tmp_path: Path) -> RunStore:
    return RunStore(tmp_path / "home")


def test_create_append_finish_and_read(store: RunStore) -> None:
    run = store.create_run(task="fix it", model="claude-opus-5-5", repo="/r", sandbox="workdir")
    assert run.status == "running"
    for seq in (1, 2):
        store.append_event(Event(run_id=run.id, seq=seq, step=0, type=EventType.RUN_START))
    store.finish_run(
        run.id, status="completed", steps=3, total_tokens=1200, cost_usd=0.05, duration_s=4.2
    )
    saved = store.get_run(run.id)
    assert saved.status == "completed"
    assert (saved.steps, saved.total_tokens, saved.cost_usd) == (3, 1200, 0.05)
    assert saved.finished_at is not None
    assert [e.seq for e in store.read_events(run.id)] == [1, 2]
    with closing(sqlite3.connect(store.db_path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_list_runs_filters_and_orders(store: RunStore) -> None:
    a = store.create_run(task="a", model="claude-opus-5-5")
    b = store.create_run(task="b", model="openai:gpt-x")
    store.finish_run(a.id, status="completed", steps=1, total_tokens=1, cost_usd=None, duration_s=1)
    assert [r.id for r in store.list_runs()] == [b.id, a.id]
    assert [r.id for r in store.list_runs(status="completed")] == [a.id]
    assert [r.id for r in store.list_runs(model="gpt")] == [b.id]
    assert len(store.list_runs(limit=1)) == 1


def test_resolve_id_by_prefix_suffix_and_last(store: RunStore) -> None:
    run = store.create_run(task="a", model="m")
    suffix = run.id.rsplit("-", 1)[1]
    assert store.resolve_id(run.id) == run.id
    assert store.resolve_id(run.id[:10]) == run.id
    assert store.resolve_id(suffix) == run.id
    other = store.create_run(task="b", model="m")
    assert store.resolve_id("last") == other.id


def test_resolve_id_errors(store: RunStore) -> None:
    with pytest.raises(RunNotFoundError, match="No runs recorded"):
        store.resolve_id("last")
    store.create_run(task="a", model="m")
    store.create_run(task="b", model="m")
    with pytest.raises(RunNotFoundError, match="matches 2 runs"):
        store.resolve_id("20")
    with pytest.raises(RunNotFoundError, match="No run matches"):
        store.resolve_id("zzzz")


def test_partial_last_line_is_skipped(store: RunStore) -> None:
    run = store.create_run(task="a", model="m")
    store.append_event(Event(run_id=run.id, seq=1, step=0, type=EventType.RUN_START))
    with store.events_path(run.id).open("a") as handle:
        handle.write('{"run_id": "trunc')  # crash mid-write
    assert len(store.read_events(run.id)) == 1


def test_run_ids_sort_by_time() -> None:
    early = new_run_id(datetime(2026, 1, 1, tzinfo=UTC))
    late = new_run_id(datetime(2026, 1, 2, tzinfo=UTC))
    assert early < late
    assert early.startswith("20260101-000000-")
